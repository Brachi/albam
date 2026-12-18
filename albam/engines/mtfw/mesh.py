from binascii import crc32
from collections import namedtuple, OrderedDict
from contextlib import contextmanager
import ctypes
from functools import lru_cache, reduce
from itertools import chain
from io import BytesIO
from struct import pack, unpack
import math
import warnings
try:
    from math import dist as get_dist
except ImportError:
    from ...lib.blender import get_dist

import bpy
from kaitaistruct import KaitaiStream
from mathutils import Matrix, Vector
import numpy as np

from ...apps import get_app_description
from ...lib.blender import (
    build_uvs,
    get_bone_indices_and_weights_per_vertex,
    get_colors_per_loop,
    get_mesh_vertex_groups,
    get_model_bounding_box,
    get_model_bounding_sphere,
    get_normals_per_loop,
    get_tangents_per_loop,
    get_uvs_per_loop,
    strip_triangles_to_triangles_list,
    triangles_list_to_triangles_strip,
)
from ...lib.misc import chunks
from ...lib.common_op import (
    apply_transform,
    delete_ob,
    move_to_collection
)
from ...lib.export_checks import check_all_objects_have_materials
from ...lib.kaitai_utils import check_recursive, parse
from ...registry import blender_registry
from ...vfs import VirtualFileData, VirtualFile
from ...exceptions import AlbamCheckFailure, AlbamExportWarning
from .bone import get_anim_retarget, get_mirror, set_anim_retarget, set_mirror
from .defines import get_shader_objects
from .material import (
    build_blender_materials,
    serialize_materials_data,
    check_mtfw_shader_group,
)
from .texture import check_dds_textures
from .structs.mod_153 import Mod153
from .structs.mod_156 import Mod156
from .structs.mod_21 import Mod21


MOD_CLASS_MAPPER = {
    153: Mod153,
    156: Mod156,
    210: Mod21,
    211: Mod21,
    212: Mod21,
}
APPID_CLASS_MAPPER = {
    "re0": Mod21,
    "re1": Mod21,
    "re5": Mod156,
    "re6": Mod21,
    "rev1": Mod21,
    "rev2": Mod21,
    "dd": Mod21,
    "dmc4": Mod153,
    # Special Edition is a 210 model - same struct as re6/rev2, materials in a
    # separate .mrl instead of embedded.
    "dmc4se": Mod21,
    "umvc3": Mod21,
}

MOD_VERSION_APPID_MAPPER = {
    153: {"dmc4"},
    156: {"re5"},
    210: {"re0", "re1", "rev1", "rev2", "dmc4se"},
    211: {"re6", "umvc3"},
    212: {"dd"},
}

DEFAULT_VERTEX_FORMAT_SKIN = 0x14D40020
DEFAULT_VERTEX_FORMAT_NONSKIN = 0xa7d7d036

VERTEX_FORMATS_MAPPER = {
    0x0: Mod156.VfSkin,
    0x1: Mod156.VfSkinEx,
    0x2: Mod156.VfNonSkin,
    0x3: Mod156.VfNonSkinCol,
    0x4: Mod156.VfSkin,  # placeholder shape
    0x5: Mod156.VfSkin,  # placeholder skin_col
    # 0x4325a03e: Mod21.Vertex4325,  # IANonSkinTBN_4M shape keys not implemented yet
    # 0x2f55c03d: Mod21.Vertex2f55,  # IASkinOTB_4WT_4M shape keys not implemented yet
    0xa14e003c: Mod21.VertexA14e,  # IANonSkinBCA
    0x2082f03b: Mod21.Vertex2082,  # IANonSkinBLA
    0xc66fa03a: Mod21.VertexC66f,  # IANonSkinBA
    0xd1a47038: Mod21.VertexD1a4,  # IANonSkinBL
    0x207d6037: Mod21.Vertex207d,  # IANonSkinBC
    0xa7d7d036: Mod21.VertexA7d7,  # IANonSkinB
    0x37a4e035: Mod21.Vertex37a4,  # IANonSkinTBNLA
    0xb6681034: Mod21.VertexB668,  # IANonSkinTBNCA
    0x9399c033: Mod21.Vertex9399,  # IANonSkinTBCA
    0x12553032: Mod21.Vertex1255,  # IANonSkinTBLA
    0x747d1031: Mod21.Vertex747d,  # IANonSkinTBNA
    0x63b6c02f: Mod21.Vertex63b6,  # IANonSkinTBNL vertex alpha
    0x926fd02e: Mod21.Vertex926f,  # IANonSkinTBNC
    0xafa6302d: Mod21.VertexAfa6,  # IANonSkinTBA
    0x5e7f202c: Mod21.Vertex5e7f,  # IANonSkinTBN
    0xb86de02a: Mod21.VertexB86d,  # IANonSkinTBL vertex alpha
    0x49b4f029: Mod21.Vertex49b4,  # IANonSkinTBC
    0xd8297028: Mod21.Vertex8297,  # IANonSkinTB
    0xcbcf7027: Mod21.VertexCbcf,  # IASkinTBNLA8wt
    0xd84e3026: Mod21.VertexD84e,  # IASkinTBC8wt
    0x75c3e025: Mod21.Vertex75c3,  # IASkinTBN8wt
    0xbb424024: Mod21.VertexBb42,  # IASkinTB8wt
    0x64593023: Mod21.Vertex6459,  # IASkinTBNLA4wt
    0x77d87022: Mod21.Vertex77d8,  # IASkinTBC4wt
    0xdA55a021: Mod21.VertexDa55,  # IASkinTBN4wt
    0x14d40020: Mod21.Vertex14d4,  # IASkinTB4wt
    0xb392101f: Mod21.VertexB392,  # IASkinTBNLA2wt
    0xa013501e: Mod21.VertexA013,  # IASkinTBC2wt
    0xd9e801d: Mod21.VertexD9e8,  # IASkinTBN2wt
    0xc31f201c: Mod21.VertexC31f,  # IASkinTB2wt
    0xd877801b: Mod21.VertexD877,  # IASkinTBNLA1wt
    0xcbf6c01a: Mod21.VertexCbf6,  # IASkinTBC1wt
    0x667b1019: Mod21.Vertex667b,  # IASkinTBN1wt
    0xa8fab018: Mod21.VertexA8fa,  # IASkinTB1wt
    0xa320c016: Mod21.VertexA320,  # IASkinBridge8wt
    0xcb68015: Mod21.VertexCb68,  # IASkinBridge4wt
    0xdb7da014: Mod21.VertexDb7d,  # IASkinBridge2wt
    0xb0983013: Mod21.VertexB098,  # IASkinBridge1wt
}

VERTEX_FORMATS_RGBA = (
    0x3,
    0xa14e003c,
    0x207d6037,
    0xb6681034,
    0x9399c033,
    0x926fd02e,
    0x49b4f029,
    0xd84e3026,
    0x77d87022,
    0xa013501e,
    0xcbf6c01a,
)

VERTEX_FORMATS_VERTEX_ALPHA = (
    0x63b6c02f,
    0xb86de02a,
)

VERTEX_FORMATS_TANGENT = (
    0x0,
    0x2,
    0x3,
    0x4,
    0x5,
    0x4325a03e,
    0x2f55c03d,
    0x37a4e035,
    0xb6681034,
    0x9399c033,
    0x12553032,
    0x747d1031,
    0x63b6c02f,
    0x926fd02e,
    0xafa6302d,
    0x5e7f202c,
    0xb86de02a,
    0x49b4f029,
    0xd8297028,
    0xcbcf7027,
    0xd84e3026,
    0x75c3e025,
    0xbb424024,
    0x64593023,
    0x77d87022,
    0xdA55a021,
    0x14d40020,
    0xb392101f,
    0xa013501e,
    0xd9e801d,
    0xc31f201c,
    0xd877801b,
    0xcbf6c01a,
    0x667b1019,
    0xa8fab018,
)

VERTEX_FORMATS_UV2 = (
    0x0,
    0x2,
    0x3,
    0x4,
    0x5,
    0x4325a03e,
    0xa14e003c,
    0x2082f03b,
    0xc66fa03a,
    0xd1a47038,
    0x37a4e035,
    0xb6681034,
    0x9399c033,
    0x12553032,
    0x747d1031,
    0x63b6c02f,
    0x926fd02e,
    0xafa6302d,
    0x5e7f202c,
    0xb86de02a,
    0xcbcf7027,
    0x75c3e025,
    0x64593023,
    0xdA55a021,
    0xb392101f,
    0xd9e801d,
    0xd877801b,
    0x667b1019,
)

VERTEX_FORMATS_UV3 = (
    0x2,
    0x2082f03b,
    0x37a4e035,
    0xb6681034,
    0x12553032,
    0x747d1031,
    0x63b6c02f,
    0xcbcf7027,
    0x64593023,
    0xb392101f,
    0xd877801b,
)

VERTEX_FORMATS_UV4 = (
    0x37a4e035,
    0xcbcf7027,
    0x64593023,
    0xb392101f,
    0xd877801b,
)

VERTEX_FORMATS_BRIDGE = (
    0xa320c016,
    0xcb68015,
    0xdb7da014,
    0xb0983013,
)

# The one game whose normals are stored signed.
#
# The vertex *structures* are the same everywhere: the shader packages of re0, re1,
# re6, rev1, rev2 and DMC4SE describe their input layouts identically (110 of 110
# layouts byte-identical), every one of them declaring the normal as IEF_S8N, and
# the ksy structs already read exactly those bytes. What differs is the *content*:
# only DMC4SE's bytes actually are signed 8-bit normalized. Scored against the
# meshes' own geometry, from the real data in tests/data and the game install:
#
#     DMC4SE   unsigned -0.33    signed +0.99
#     re1      unsigned +0.92    signed -0.43
#     rev2     unsigned +1.00    signed -0.58
#     dd       unsigned +0.07    signed -0.15   (neither - its own layout work)
#
# So the declaration is what the shader is told, not proof of what a game's
# exporter wrote, and the convention has to be measured per game. Reading DMC4SE's
# bytes as unsigned gives a value of the wrong sign and half the magnitude; export
# encodes them back the same way. Every other game keeps the unsigned decode, and
# any new one has to be checked against its own geometry before being added here.
VERTEX_NORMALS_SIGNED_APPS = {"dmc4se"}

# Angle above which an edge is hard when a mesh has no usable stored normals.
GEOMETRY_SHADING_ANGLE = 60.0

# Of those, the layouts whose normal is one packed word (IEF_SCMP3N) instead of
# three signed bytes (IEF_S8N). Hashes of DMC4SE's own input layouts, read from
# AppShaderPackage.mfx: the bridge and NonSkinB families.
VERTEX_NORMALS_PACKED_HASHES = {
    0xb0983,  # IASkinBridge1wt
    0xdb7da,  # IASkinBridge2wt
    0xcb68,   # IASkinBridge4wt
    0xa320c,  # IASkinBridge8wt
    0x5d5ad,  # IASkinBridge4wt4M
    0xa7d7d,  # IANonSkinB
    0x207d6,  # IANonSkinBC
    0xd1a47,  # IANonSkinBL
    0x8a618,  # IANonSkinBL_LA
    0xc66fa,  # IANonSkinBA
    0x2082f,  # IANonSkinBLA
    0xa14e0,  # IANonSkinBCA
    0xefc14,  # IASkinVelocytyEdge
}

VERTEX_FORMATS_NORMAL4 = (
    0xa14e003c,
    0x2082f03b,
    0xc66fa03a,
    0xd1a47038,
    0x207d6037,
    0xa7d7d036,
    0xa320c016,
    0xcb68015,
    0xdb7da014,
    0xb0983013,
)
VERTEX_FORMATS_BONE_LIMIT = {
    0x1: 8,
    0x0: 4,
    0x4: 4,
    0x5: 4,
    0xcbcf7027: 8,  # IASkinTBNLA8wt
    0xd84e3026: 8,  # IASkinTBC8wt
    0x75c3e025: 8,  # IASkinTBN8wt
    0xbb424024: 8,  # IASkinTB8wt
    0x64593023: 4,  # IASkinTBNLA4wt
    0x77d87022: 4,  # IASkinTBC4wt
    0xdA55a021: 4,  # IASkinTBN4wt
    0x14d40020: 4,  # IASkinTB4wt
    0xb392101f: 2,  # IASkinTBNLA2wt
    0xa013501e: 2,  # IASkinTBC2wt
    0xd9e801d: 2,  # IASkinTBN2wt
    0xc31f201c: 2,  # IASkinTB2wt
    0xd877801b: 1,  # IASkinTBNLA1wt
    0xcbf6c01a: 1,  # IASkinTBC1wt
    0x667b1019: 1,  # IASkinTBN1wt
    0xa8fab018: 1,  # IASkinTB1wt
    0xa320c016: 8,  # IASkinBridge8wt
    0xcb68015: 4,  # IASkinBridge4wt
    0xdb7da014: 2,  # IASkinBridge2wt
    0xb0983013: 1,  # IASkinBridge1wt
}

VERTEX_FORMAT_POS3S2 = [
    0xd877801b,
    0xcbf6c01a,
    0x667b1019,
    0xb0983013,
    0xa8fab018,
]

BBOX_AFFECTED = [
    0x667B1019,
    0xCBF6C01A,
    0xB0983013,
    0xA8FAB018,
    0xD877801B,
]

VERSIONS_USE_BONE_PALETTES = {153, 156}
VERSIONS_BONES_BBOX_AFFECTED = {210, 211, 212}
VERSIONS_USE_TRISTRIPS = {153, 156, 212}
# The versions mod-21.ksy covers, which size their index buffer as
# num_indices * 2 rather than (num_indices * 2) - 2.
VERSIONS_MOD_21 = {210, 211, 212}

# A vertex format id packs two things into 32 bits:
#
#     (hash of the input layout's shader object name << 12) | its index in the
#     game's own mfx list
#
# The hash names the declaration - IASkinTB4wt, IANonSkinB, IASkinBridge8wt - and
# that is what decides the vertex fields albam decodes. The index is only a
# position in a list, and it drifts: DMC4SE's list carries one input layout that
# the games albam's ids were taken from did not, which moves every one of the 40
# layouts albam knows exactly one index later - hence its files say 0xA8FAB019
# where albam's tables say 0xA8FAB018. Keying on the hash means list order cannot
# land on the wrong layout, whether a game shifts it by one or by fifty - and
# mod-21.ksy switches on the hash for the same reason.
VERTEX_FORMAT_INDEX_BITS = 12
VERTEX_FORMAT_HASH_SHIFT = VERTEX_FORMAT_INDEX_BITS
VERTEX_FORMAT_INDEX_MASK = (1 << VERTEX_FORMAT_INDEX_BITS) - 1

# Formats mod-21.ksy parses that VERTEX_FORMATS_MAPPER deliberately omits: the
# two shape-key ones are unimplemented. They do import, so the lookup below has
# to resolve them.
VERTEX_FORMATS_IMPORT_ONLY = {0x4325a03e, 0x2f55c03d}

# hash -> the id albam's tables are keyed on, built from those tables so the two
# cannot disagree. The 0x0-0x5 export aliases share hash 0 and are skipped.
VERTEX_FORMAT_HASH_TO_ID = {
    vertex_format >> VERTEX_FORMAT_HASH_SHIFT: vertex_format
    for vertex_format in (*VERTEX_FORMATS_MAPPER, *VERTEX_FORMATS_IMPORT_ONLY)
    if vertex_format >> VERTEX_FORMAT_HASH_SHIFT
}


@lru_cache(maxsize=None)
def _vertex_format_indices(app_id):
    """hash -> the index `app_id`'s own mfx gives that input layout.

    The per-game half of the id, straight out of defines/shader-objects.json
    (written by scripts/dump_mfx.py). Empty for a game whose mfx albam has never
    seen; its files then keep albam's index, which is what happened before the
    per-game half was read at all.
    """
    indices = {}
    for data in get_shader_objects().values():
        index = data["apps"].get(app_id, {}).get("shader_object_index")
        if index is not None:
            indices[data["hash"]] = index
    return indices


def _to_canonical_vertex_format(vertex_format):
    """The id albam's tables are keyed on, from an id a file carries."""
    return VERTEX_FORMAT_HASH_TO_ID.get(vertex_format >> VERTEX_FORMAT_HASH_SHIFT)


def _to_file_vertex_format(app_id, vertex_format):
    """The id `app_id` reads, from the id albam keys on: same hash, its index."""
    fmt_hash = vertex_format >> VERTEX_FORMAT_HASH_SHIFT
    index = _vertex_format_indices(app_id).get(fmt_hash)
    if index is None:
        return vertex_format
    return (fmt_hash << VERTEX_FORMAT_HASH_SHIFT) | (index & VERTEX_FORMAT_INDEX_MASK)


def _derive_153_156_vertex_formats(mod):
    """Give mod-153/156 meshes the `vertex_format` the rest of the importer reads.

    Their files carry the layout on the *material* (`vtype`, 0..5) rather than on
    the mesh, and the ksy's own `vertices` switch keys off that same value - so
    the number is copied across, not converted. It is what VERTEX_FORMATS_MAPPER
    holds for ids 0x0..0x5.
    """
    materials = getattr(getattr(mod, "materials_data", None), "materials", None) or []
    for mesh in mod.meshes_data.meshes:
        if mesh.idx_material >= len(materials):
            continue
        mesh.vertex_format = materials[mesh.idx_material].vtype


def _canonicalize_vertex_formats(app_id, mod):
    """Key every mesh's vertex format on albam's id, once, per import.

    Must run before anything reads `mesh.vertices`: the kaitai instance computes
    and caches that list on first access, so an id the ksy switch cannot match
    would cache an empty one and the mesh would be skipped for the rest of the
    import.

    Raises for a layout albam has no vertex class for, naming the id as the file
    carries it: a silently mesh-less model is how a wrong app id or an
    unimplemented layout used to look, and it is indistinguishable from a model
    that really has no geometry.
    """
    if not mod.header.num_meshes or not getattr(mod, "meshes_data", None):
        return
    if mod.header.version not in VERSIONS_MOD_21:
        # mod-153 and mod-156 have no vertex format of their own: the layout is
        # the *material's* `vtype` (0..5), which is what the ksy's vertices
        # switch reads, and those five values are exactly the Mod156.Vf* keys in
        # VERTEX_FORMATS_MAPPER. Without this every mesh of an re5 or dmc4 model
        # raised AttributeError on `mesh.vertex_format` and the whole model
        # imported with no geometry at all.
        _derive_153_156_vertex_formats(mod)
        return
    unknown = set()
    for mesh in mod.meshes_data.meshes:
        file_vertex_format = mesh.vertex_format
        canonical = _to_canonical_vertex_format(file_vertex_format)
        if canonical is None:
            unknown.add(file_vertex_format)
            continue
        mesh.vertex_format = canonical
    if unknown:
        listed = ", ".join(hex(v) for v in sorted(unknown))
        raise AlbamCheckFailure(
            "This model uses a vertex format albam doesn't know",
            details=(f"Unrecognised vertex format(s): {listed} (app '{app_id}'); the "
                     "upper 20 bits are an input-layout hash albam has no vertex class "
                     "for, the low 12 only its index in this game's list"),
            solution=("Double check that the correct App is selected. If it is, this "
                      "game ships an input layout albam has not implemented yet")
        )


# Dragon's Dogma's level_of_detail is a bit mask of the distances a mesh is drawn at
# (bit 0 = near). Every mask with bit 0 set (1, 3, 7, 15) belongs to the main model.
MAIN_LODS = {
    "re0": [1, 255],
    "re1": [1, 255],
    "re5": [1, 255],
    "re6": [1, 3, 255],
    "rev1": [1, 255],
    "rev2": [1, 255],
    "dd": [1, 3, 7, 15, 255],
    "dmc4": [1, 255],
    "dmc4se": [1, 255],
    "umvc3": [255],  # its models ship a single LOD, always 255
}


def _validate_app_id_for_mod(app_id, mod_bytes):
    if len(mod_bytes) < 5:
        raise AlbamCheckFailure(
            "This .mod file appears to be truncated or corrupted",
            details=f"The file is only {len(mod_bytes)} bytes long",
            solution="Re-extract this file from the game's archive and try importing it again"
        )
    id_magic = mod_bytes[0:3]
    version = mod_bytes[4]

    app_desc = get_app_description(app_id)

    if id_magic != b'MOD':
        raise AlbamCheckFailure(
            "The file to import doesn't seem to be valid for "
            f"the app '{app_desc}'",
            details=f"The file has an incorrect ID Magic: {id_magic}",
            solution=f"Double check that this is a file from {app_desc}"
        )
    try:
        app_ids = MOD_VERSION_APPID_MAPPER[version]
        if app_id not in app_ids:
            # say which game the version *does* belong to: "invalid version
            # (153) for <this app>" alone reads like a mapper bug, when it
            # usually means the file was taken from another game's install
            owners = ", ".join(get_app_description(other) for other in app_ids)
            raise AlbamCheckFailure(
                "The file to import doesn't seem to be valid for "
                f"the app '{app_desc}'",
                details=(f"The file has an invalid version ({version}) for {app_desc}; "
                         f"version {version} belongs to {owners}"),
                solution=(f"Select '{owners}' as the app and re-import, or double check "
                          f"that this file comes from {app_desc}"))
    except KeyError:
        raise AlbamCheckFailure(
            f"The version of this file ({version}) is not supported",
            details=f"The file has an invalid version ({version}) for {app_desc}",
            solution=f"Double check that this is a file from {app_desc}"
        )


@blender_registry.register_import_function(app_id="re0", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="re1", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="re5", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="re6", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="rev1", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="rev2", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="dd", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="dmc4", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="dmc4se", extension="mod", albam_asset_type="MODEL")
@blender_registry.register_import_function(app_id="umvc3", extension="mod", albam_asset_type="MODEL")
def build_blender_model(vfile: VirtualFile, context: bpy.types.Context) -> bpy.types.Object:
    app_id = vfile.app_id
    mod_bytes = vfile.get_bytes()
    _validate_app_id_for_mod(app_id, mod_bytes)
    mod_version = mod_bytes[4]

    ModCls = MOD_CLASS_MAPPER[mod_version]
    mod = parse(ModCls, mod_bytes, app_id)
    _canonicalize_vertex_formats(app_id, mod)

    import_settings = context.scene.albam.import_settings

    bl_object_name = vfile.display_name
    bbox_data = _create_bbox_data(mod)
    skeleton = None if mod.header.num_bones == 0 else build_blender_armature(
        app_id, mod, bl_object_name, bbox_data)
    bl_object = skeleton or bpy.data.objects.new(bl_object_name, None)
    materials = build_blender_materials(
        vfile, context, mod, bl_object_name)
    imported_lods = MAIN_LODS.get(app_id)

    for i, mesh in enumerate(mod.meshes_data.meshes):
        if import_settings.import_only_main_lods and mesh.level_of_detail not in imported_lods:
            continue
        try:
            name = f"{bl_object_name}_{str(i).zfill(4)}"
            material_hash = _get_material_hash(mod, mesh, app_id)

            bl_mesh_ob = build_blender_mesh(
                app_id, mod, mesh, name, bbox_data, mod_version in VERSIONS_USE_TRISTRIPS
            )
            bl_mesh_ob.parent = bl_object
            if skeleton:
                modifier = bl_mesh_ob.modifiers.new(
                    type="ARMATURE", name="armature")
                modifier.object = skeleton
                modifier.use_vertex_groups = True

            if materials.get(material_hash):
                bl_mesh_ob.data.materials.append(materials[material_hash])
            else:
                print(f"[{bl_object_name}] material {material_hash} not found")

        except Exception as err:
            print(f"[{bl_object_name}] error building mesh {i} {err}")
            continue

    return bl_object


def build_blender_mesh(app_id, mod, mesh, name, bbox_data, use_tri_strips=False):
    me_ob = bpy.data.meshes.new(name)
    ob = bpy.data.objects.new(name, me_ob)

    locations = []
    normals = []
    uvs_1 = []
    uvs_2 = []
    uvs_3 = []
    uvs_4 = []
    vertex_colors = []
    weights_per_bone = {}

    for vertex_index, vertex in enumerate(mesh.vertices):
        _process_locations(mod.header.version, mesh, vertex, locations, bbox_data)
        _process_normals(vertex, normals, app_id, mesh.vertex_format)
        _process_uvs(vertex, uvs_1, uvs_2, uvs_3, uvs_4)
        _process_vertex_colors(mod.header.version, vertex, vertex_colors)
        _process_weights(mod, mesh, vertex, vertex_index, weights_per_bone)

    indices = strip_triangles_to_triangles_list(
        mesh.indices) if use_tri_strips else mesh.indices

    if min(indices) >= mesh.first_index:  # backwards compability workaround
        # convert indices for this mesh only, so they start at zero
        indices = [tri_idx - mesh.first_index for tri_idx in indices]
    # Blender crashes with corrrupt indices
    assert min(indices) >= 0, "Bad face indices"
    # Blender crashes with an empty sequence
    assert locations, "No vertices could be processed"

    me_ob.from_pydata(locations, [], chunks(indices, 3))

    if _uses_packed_normal(app_id, mesh.vertex_format):
        # see _shade_from_geometry: that slot is a tangent, not a normal
        _shade_from_geometry(me_ob)
    else:
        _build_normals(me_ob, normals)
    build_uvs(me_ob, uvs_1, "uv1")
    build_uvs(me_ob, uvs_2, "uv2")
    build_uvs(me_ob, uvs_3, "uv3")
    build_uvs(me_ob, uvs_4, "uv4")
    _build_vertex_colors(me_ob, vertex_colors, "vc")
    _build_weights(ob, weights_per_bone)

    custom_properties = me_ob.albam_custom_properties.get_custom_properties_for_appid(
        app_id)
    custom_properties.copy_custom_properties_from(mesh)
    # XXX TMP hack, TODO convert vertex formats to enums
    if app_id != "re5":
        custom_properties.vertex_format = hex(mesh.vertex_format)
    return ob


def _process_locations(mod_version, mesh, vertex, vertices_out, bbox_data):
    x = vertex.position.x
    y = vertex.position.y
    z = vertex.position.z

    w = getattr(vertex.position, "w", None)
    if w is not None and mod_version in (153, 156):
        x = x / 32767 * bbox_data.width + bbox_data.min_x
        y = y / 32767 * bbox_data.height + bbox_data.min_y
        z = z / 32767 * bbox_data.depth + bbox_data.min_z

    elif (w is not None and mod_version in (210, 211, 212)) or (
            mod_version in (210, 211, 212) and mesh.vertex_format in BBOX_AFFECTED):
        x = x / 32767 * bbox_data.dimension + bbox_data.min_x
        y = y / 32767 * bbox_data.dimension + bbox_data.min_y
        z = z / 32767 * bbox_data.dimension + bbox_data.min_z

    # Y-up to z-up and cm to m
    vertices_out.append((x * 0.01, -z * 0.01, y * 0.01))


def _uses_packed_normal(app_id, vertex_format):
    """Whether this vertex format stores its normal as one IEF_SCMP3N word."""
    if app_id not in VERTEX_NORMALS_SIGNED_APPS:
        return False
    return (vertex_format >> 12) in VERTEX_NORMALS_PACKED_HASHES


def _decode_scmp3n(word):
    """A packed R10G10B10A2_SNORM word as (x, y, z) in [-1, 1]."""
    return tuple(((word >> shift) & 0x3FF) / 511.0 - 1.0 for shift in (0, 10, 20))


def _encode_scmp3n(x, y, z):
    """(x, y, z) in [-1, 1] as a packed R10G10B10A2_SNORM word."""
    def component(value):
        return min(1023, max(0, round((value * 0.5 + 0.5) * 1023)))

    return component(x) | (component(y) << 10) | (component(z) << 20) | (3 << 30)


def _decode_s8n(value):
    """A signed 8-bit normalized byte (IEF_S8N) as a float in [-1, 1]."""
    return ((value - 256) if value > 127 else value) / 127.0


def _encode_s8n(value):
    """A float in [-1, 1] as a signed 8-bit normalized byte."""
    return min(127, max(-128, round(value * 127))) & 0xFF


def _process_normals(vertex, normals_out, app_id=None, vertex_format=0):
    if not hasattr(vertex, "normal"):
        return
    if _uses_packed_normal(app_id, vertex_format):
        return  # that slot is a tangent, not a normal - see _shade_from_geometry
    elif app_id in VERTEX_NORMALS_SIGNED_APPS:
        # IEF_S8N: signed bytes, not the unsigned 0..255 the older games use
        x = _decode_s8n(vertex.normal.x)
        y = _decode_s8n(vertex.normal.y)
        z = _decode_s8n(vertex.normal.z)
    else:
        # from [0, 255] o [-1, 1]
        x = ((vertex.normal.x / 255) * 2) - 1
        y = ((vertex.normal.y / 255) * 2) - 1
        z = ((vertex.normal.z / 255) * 2) - 1
    # y up to z up
    normals_out.append((x, -z, y))


def _fix_nan_uv(u, v):
    if u != u or v != v:
        return 0.0, 0.0
    return u, v


def _process_uvs(vertex, uvs_1_out, uvs_2_out, uvs_3_out, uvs_4_out):
    if not hasattr(vertex, "uv"):
        return
    u = unpack("e", bytes(vertex.uv.u))[0]
    v = unpack("e", bytes(vertex.uv.v))[0]
    uvs_1_out.extend((u, 1 - v))

    if not hasattr(vertex, "uv2"):
        return
    u = unpack("e", bytes(vertex.uv2.u))[0]
    v = unpack("e", bytes(vertex.uv2.v))[0]
    u, v = _fix_nan_uv(u, v)
    uvs_2_out.extend((u, 1 - v))

    if not hasattr(vertex, "uv3"):
        return
    u = unpack("e", bytes(vertex.uv3.u))[0]
    v = unpack("e", bytes(vertex.uv3.v))[0]
    u, v = _fix_nan_uv(u, v)
    uvs_3_out.extend((u, 1 - v))

    if not hasattr(vertex, "uv4"):
        return
    u = unpack("e", bytes(vertex.uv4.u))[0]
    v = unpack("e", bytes(vertex.uv4.v))[0]
    u, v = _fix_nan_uv(u, v)
    uvs_4_out.extend((u, 1 - v))


def _process_vertex_colors(mod_version, vertex, rgba_out):
    if not hasattr(vertex, "rgba"):
        return
    b = vertex.rgba.x / 255
    g = vertex.rgba.y / 255
    r = vertex.rgba.z / 255
    a = vertex.rgba.w / 255
    rgba_out.append((r, g, b, a))


def _process_weights(mod, mesh, vertex, vertex_index, weights_per_bone):
    if not hasattr(vertex, "bone_indices"):
        return
    bone_indices = _get_bone_indices(mod, mesh, vertex.bone_indices)
    weights = _get_weights(mod, mesh, vertex)

    for bi, bone_index in enumerate(bone_indices):
        weight = weights[bi]
        if not weight:
            continue
        bone_data = weights_per_bone.setdefault(bone_index, [])
        bone_data.append((vertex_index, weights[bi]))

    return weights_per_bone


def _get_bone_indices(mod, mesh, bone_indices):
    mapped_bone_indices = []

    if mod.header.version in VERSIONS_USE_BONE_PALETTES:
        bone_palette = mod.bones_data.bone_palettes[mesh.idx_bone_palette]
        for bi, bone_index in enumerate(bone_indices):
            if bone_index >= bone_palette.unk_01:
                real_bone_index = mod.bones_data.bone_map[bone_index]
            else:
                try:
                    real_bone_index = mod.bones_data.bone_palettes[
                        mesh.idx_bone_palette].indices[bone_index]
                except IndexError:
                    # Behaviour not observed in original files so far
                    real_bone_index = bone_index
            mapped_bone_indices.append(real_bone_index)
    elif mesh.vertex_format in (
        0xC31F201C,
        0xB392101F,
        0xd9e801d,
    ):
        b1 = int(unpack("e", bone_indices[0])[0])
        b2 = int(unpack("e", bone_indices[1])[0])
        mapped_bone_indices.extend((b1, b2))
    elif mesh.vertex_format == 0xdb7da014:
        b1 = bone_indices[0]
        b2 = bone_indices[2]
        mapped_bone_indices.extend((b1, b2))
    else:
        mapped_bone_indices = bone_indices

    return mapped_bone_indices


def _get_weights(mod, mesh, vertex):
    if mod.header.version in (153, 156) or mesh.vertex_format in (0xCB68015, 0xa320c016):
        return tuple([w / 255 for w in vertex.weight_values])

    # Assuming all vertex formats share this pattern.
    # TODO: verify
    if len(vertex.bone_indices) == 1:
        return (1.0,)
    # 2w
    elif mesh.vertex_format in (
        0xC31F201C,
        0xDB7DA014,
        0xb392101f,
        0xd9e801d,
    ):
        w1 = vertex.position.w / 32767
        w2 = 1.0 - w1
        return (w1, w2)
    # 4w
    elif mesh.vertex_format in (
        0x14D40020,
        0x2F55C03D,
        0x64593023,
        0xDA55A021,
        0x77D87022,
    ):
        w1 = vertex.position.w / 32767
        w2 = unpack("e", bytes(vertex.weight_values[0]))[0]
        w3 = unpack("e", bytes(vertex.weight_values[1]))[0]
        w4 = round(1.0 - w1 - w2 - w3, 3)
        return (w1, w2, w3, w4)
    # 8w
    elif mesh.vertex_format in (
        0x75C3E025,
        0xCBCF7027,
        0xBB424024,
        0xD84E3026,
    ):
        w1 = vertex.position.w / 32767
        w2 = vertex.weight_values[0] / 255
        w3 = vertex.weight_values[1] / 255
        w4 = vertex.weight_values[2] / 255
        w5 = vertex.weight_values[3] / 255
        w6 = unpack("e", bytes(vertex.weight_values2[0]))[0]
        w7 = unpack("e", bytes(vertex.weight_values2[1]))[0]
        w8 = 1.0 - w1 - w2 - w3 - w4 - w5 - w6 - w7
        return (w1, w2, w3, w4, w5, w6, w7, w8)
    else:
        print(
            f"Can't get weights for vertex_format '{hex(mesh.vertex_format)}'")
        return (0, 0, 0, 0)


def _shade_from_geometry(bl_mesh):
    """Shade a mesh from its own geometry, keeping hard edges by angle.

    For the layouts whose "Normal" slot turns out to hold a packed tangent: there
    is no normal in the file to read, so the mesh supplies one.
    """
    bl_mesh.polygons.foreach_set("use_smooth", [True] * len(bl_mesh.polygons))
    if hasattr(bl_mesh, "set_sharp_from_angle"):
        bl_mesh.set_sharp_from_angle(angle=math.radians(GEOMETRY_SHADING_ANGLE))
    bl_mesh.update()


def _build_normals(bl_mesh, normals):
    if not normals:
        return
    try:
        bl_mesh.create_normals_split()
    except AttributeError:
        # blender 4.1+
        pass
    bl_mesh.validate(clean_customdata=False)
    bl_mesh.update(calc_edges=True)
    # bl_mesh.polygons.foreach_set("use_smooth", [True] * len(bl_mesh.polygons))

    vert_normals = np.array(normals, dtype=np.float32)
    norms = np.linalg.norm(vert_normals, axis=1, keepdims=True)
    np.divide(vert_normals, norms, out=vert_normals, where=norms != 0)

    bl_mesh.normals_split_custom_set_from_vertices(vert_normals)
    try:
        bl_mesh.use_auto_smooth = True
    except AttributeError:
        # blender 4.1+
        pass


def _build_vertex_colors(bl_mesh, vertex_colors, name="imported_colors"):
    if len(vertex_colors) > 0:
        # FLOAT_COLOR, not BYTE_COLOR, even though the file's colors are one
        # byte per channel: Blender stores a BYTE_COLOR attribute as sRGB
        # bytes and exposes it through `.color` in scene linear, converting
        # each way, and 73 of 256 byte values do not survive that pair of
        # conversions. A float attribute holds `byte / 255` exactly, so the
        # round trip is lossless without reinterpreting what the byte means.
        #
        # TODO: verify what the engine actually does with these values. They
        # are written here as scene linear (`byte / 255`), which is what
        # Albam has always done, but that is an assumption, not a checked
        # fact - MT Framework may well treat them as sRGB, in which case
        # every imported model shades too bright in Blender by roughly the
        # sRGB curve (byte 128 would be 0.216 linear rather than 0.502).
        # Nothing here settles it: this is a round trip property, and both
        # readings round trip exactly. To settle it, compare an in-game
        # screenshot of stage geometry with strong vertex color variation
        # against a Blender render of the same model with the attribute
        # driving base color, or check what an independent MT Framework tool
        # assumes. If it turns out to be sRGB, write via `.color_srgb` here
        # and read via `.color_srgb` in _get_vertex_colors - both sides have
        # to move together, since either alone shifts every color.
        color_layer = bl_mesh.color_attributes.new(name=name, domain='CORNER', type='FLOAT_COLOR')
        for poly in bl_mesh.polygons:
            for loop_index in poly.loop_indices:
                loop = bl_mesh.loops[loop_index]
                if vertex_colors[loop.vertex_index]:
                    color_layer.data[loop_index].color = vertex_colors[loop.vertex_index]


def _build_weights(bl_obj, weights_per_bone):
    if not weights_per_bone:
        return
    for bone_index, data in weights_per_bone.items():
        vg = bl_obj.vertex_groups.new(name=str(bone_index))
        for vertex_index, weight_value in data:
            vg.add((vertex_index,), weight_value, "ADD")


def build_blender_armature(app_id, mod, armature_name, bbox_data):
    armature = bpy.data.armatures.new(armature_name)
    armature_ob = bpy.data.objects.new(armature_name, armature)
    armature_ob.show_in_front = True

    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    for i in bpy.context.scene.objects:
        i.select_set(False)
    bpy.context.collection.objects.link(armature_ob)
    bpy.context.view_layer.objects.active = armature_ob
    armature_ob.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")

    blender_bones = []
    # Head and rest rotation both come from the joint's own local matrix
    # (JOINT_INFO.offset for the position, mLmat's rotation part for the frame).
    poses = _bone_poses_in_blender_space(app_id, mod, bbox_data)
    # TODO: do it at blender level
    # non_deform_bone_indices = get_non_deform_bone_indices(mod)
    for i, bone in enumerate(mod.bones_data.bones_hierarchy):
        blender_bone = armature.edit_bones.new(str(i))
        valid_parent = bone.idx_parent < 255
        blender_bone.parent = blender_bones[bone.idx_parent] if valid_parent else None
        # blender_bone.use_deform = False if i in non_deform_bone_indices else True

        head, rotation = poses[i]
        blender_bone.head = head
        # Blender bones point along their local +Y; using the joint's own frame for
        # both the direction and the roll reproduces its rotation exactly, and the
        # animation channels (which store the joint's local rotation) then apply on
        # top of the same frame the engine uses.
        blender_bone.tail = [head[axis] + rotation[axis][1] * 0.01 for axis in range(3)]
        blender_bone.align_roll([rotation[axis][2] for axis in range(3)])
        blender_bones.append(blender_bone)

    # Values after leaving edit mode: a pose bone exists only once the edit
    # bone it mirrors has been committed.
    bone_names = [b.name for b in blender_bones]
    bpy.ops.object.mode_set(mode="OBJECT")

    for i, bone in enumerate(mod.bones_data.bones_hierarchy):
        pose_bone = armature_ob.pose.bones[bone_names[i]]
        set_anim_retarget(pose_bone, app_id, str(bone.idx_anim_map))
        # The format spells this three ways and all three have to survive: 255
        # for a bone with no mirror at all, the bone's own index for one that
        # mirrors itself, and another index for a real pair. Empty carries the
        # first; the other two are just the name of the bone pointed at.
        if bone.idx_mirror >= len(bone_names):
            set_mirror(pose_bone, app_id, "")
        else:
            set_mirror(pose_bone, app_id, bone_names[bone.idx_mirror])

    return armature_ob


AXIS_SWAP = Matrix((
    (1.0, 0.0, 0.0),
    (0.0, 0.0, -1.0),
    (0.0, 1.0, 0.0),
))


def _bone_poses_in_blender_space(app_id, mod, bbox_data):
    """Every bone's head and rest rotation in Blender space.

    The joint's own transform is `mLmat` (the ksy's `parent_space_matrices`):
    rotation plus translation, and its translation is exactly `JOINT_INFO.offset`
    - measured over every joint of DMC4SE's pl000/pl006/pl007/pl008 and the re1 and
    dd fixtures, with zero differences. Walking those matrices down the hierarchy
    therefore gives both the position (what the old offset-chain walk produced for
    every joint whose parent is unrotated) and the rest rotation, which is what
    Albam used to throw away: `uModel::Joint` carries that rotation as `mQuat` and
    the inverse bind matrices are built from it.

    Returns [(head, rotation)], both in Blender space, rotation as a 3x3.
    """
    bones = mod.bones_data.bones_hierarchy
    local_matrices = getattr(mod.bones_data, "parent_space_matrices", None)
    if not local_matrices or len(local_matrices) < len(bones):
        # A struct with no local matrices keeps the inverse-bind walk.
        heads = _bone_heads_in_file_space(app_id, mod, bbox_data)
        return [([head[0] * 0.01, -head[2] * 0.01, head[1] * 0.01],
                 AXIS_SWAP @ Matrix.Identity(3) @ AXIS_SWAP.transposed())
                for head in heads]

    # DirectX stores row vectors, so transposing turns the matrix around the right
    # way; the axis swap then takes the file's Y-up frame to Blender's Z-up one.
    locals_blender = [_to_bl_matrix(matrix) for matrix in local_matrices]
    worlds = [None] * len(bones)
    poses = [None] * len(bones)
    # Parents come first in every model seen so far, but an out-of-order file still
    # resolves in a couple of passes.
    for _pass in range(4):
        pending = False
        for index, local in enumerate(locals_blender):
            if worlds[index] is not None:
                continue
            parent_index = bones[index].idx_parent
            if parent_index >= len(bones):
                worlds[index] = local
            elif worlds[parent_index] is not None:
                worlds[index] = worlds[parent_index] @ local
            else:
                pending = True
        if not pending:
            break

    for index, world in enumerate(worlds):
        if world is None:
            continue
        translation = world.to_translation()
        rotation = AXIS_SWAP @ world.to_3x3() @ AXIS_SWAP.transposed()
        # the swap leaves a unit rotation orthonormal; guard against float drift
        poses[index] = ([translation[0] * 0.01, -translation[2] * 0.01,
                         translation[1] * 0.01], rotation)
    return poses


def _bone_heads_in_file_space(app_id, mod, bbox_data):
    """Every bone's head, in the file's own units - only for structs without mLmat.

    Kept for the .mod versions whose bone data has no local matrix array; the
    version 21x structs all go through `_bone_poses_in_blender_space` instead.
    """
    bones = mod.bones_data.bones_hierarchy
    if app_id == "umvc3":
        # umvc3's inverse bind matrices don't survive the bbox transform every
        # other version-21x app needs: past the first two bones the positions they
        # produce drift off the skeleton entirely, while walking the parent-space
        # matrices down the hierarchy lands every bone where the mesh expects it.
        return [_transform_parent_matrix(mod, index) for index in range(len(bones))]

    matrix_heads = [_transform_inverse_bind_matrix(mod, matrix, bbox_data)
                    for matrix in mod.bones_data.inverse_bind_matrices]
    heads = [None] * len(bones)
    from_matrix = []

    def placeable(index, bone):
        """Whether this bone's own offset can place it from an already placed parent."""
        offset = (bone.location.x, bone.location.y, bone.location.z)
        length = sum(value * value for value in offset) ** 0.5
        stored = bone.parent_distance
        return abs(length - stored) <= 0.01 * stored + 1e-3

    # A root bone's offset is its absolute position; a child's is relative to its
    # parent. Parents come first in every model seen so far, but an out-of-order
    # file still resolves in a couple of passes.
    for _pass in range(4):
        pending = False
        for index, bone in enumerate(bones):
            if heads[index] is not None:
                continue
            parent_index = bone.idx_parent
            if parent_index >= 255:
                if placeable(index, bone):
                    heads[index] = [bone.location.x, bone.location.y, bone.location.z]
                else:
                    heads[index] = matrix_heads[index]
                    from_matrix.append(index)
                continue
            if parent_index >= len(bones) or heads[parent_index] is None:
                pending = True
                continue
            if not placeable(index, bone):
                heads[index] = matrix_heads[index]
                from_matrix.append(index)
                continue
            parent_head = heads[parent_index]
            heads[index] = [parent_head[axis] + (bone.location.x, bone.location.y,
                                                 bone.location.z)[axis]
                            for axis in range(3)]
        if not pending:
            break
    for index, head in enumerate(heads):
        if head is None:
            heads[index] = matrix_heads[index]
            from_matrix.append(index)
    if from_matrix:
        print(f"[armature] {len(from_matrix)} bone position(s) taken from their bind "
              f"matrices, the rest from the file's own offsets: "
              f"{sorted(from_matrix)[:8]}{'...' if len(from_matrix) > 8 else ''}")
    return heads


def _to_file_matrix(matrix):
    """A Blender-axis matrix in the file's axes (rotation and translation)."""
    basis = Matrix((
        (1.0, 0.0, 0.0, 0.0),
        (0.0, 0.0, 1.0, 0.0),
        (0.0, -1.0, 0.0, 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    return basis @ matrix @ basis.transposed()


def _to_bl_matrix(m):
    bl_matrix = Matrix((
        (m.row_1.x, m.row_1.y, m.row_1.z, m.row_1.w),
        (m.row_2.x, m.row_2.y, m.row_2.z, m.row_2.w),
        (m.row_3.x, m.row_3.y, m.row_3.z, m.row_3.w),
        (m.row_4.x, m.row_4.y, m.row_4.z, m.row_4.w),
    )).transposed()  # directx to opengl style

    return bl_matrix


def _transform_parent_matrix(mod, bone_index):
    bone = mod.bones_data.bones_hierarchy[bone_index]
    parents = _get_parents(mod, bone)
    local_matrices = [mod.bones_data.parent_space_matrices[pi] for pi in parents]
    local_matrices.append(mod.bones_data.parent_space_matrices[bone_index])
    local_matrices = [_to_bl_matrix(m) for m in local_matrices]

    world_matrix = reduce(lambda m1, m2: m1 @ m2, local_matrices)
    return world_matrix.to_translation()


def _get_parents(mod, bone):
    parents = []
    current_parent_id = bone.idx_parent

    while current_parent_id != 255:
        parent = mod.bones_data.bones_hierarchy[current_parent_id]
        parents.append(current_parent_id)
        current_parent_id = parent.idx_parent
    parents.reverse()
    return parents


def _transform_inverse_bind_matrix(mod, matrix, bbox_data):
    m = matrix
    bl_matrix = Matrix((
        (m.row_1.x, m.row_1.y, m.row_1.z, m.row_1.w),
        (m.row_2.x, m.row_2.y, m.row_2.z, m.row_2.w),
        (m.row_3.x, m.row_3.y, m.row_3.z, m.row_3.w),
        (m.row_4.x, m.row_4.y, m.row_4.z, m.row_4.w),
    )).transposed()  # directx to opengl style

    if mod.header.version in VERSIONS_BONES_BBOX_AFFECTED:
        # bbox-space to global-space
        scale_matrix = Matrix.Scale(bbox_data.dimension, 4)
        # create a translation matrix that doesn't affect scale component
        translation_matrix = (
            Matrix.Translation((bbox_data.min_x, bbox_data.min_y, bbox_data.min_z)) - Matrix.Scale(1, 4)
        )
        rot_x, rot_y, rot_z = bl_matrix.to_euler("XYZ")
        rotation_matrix = (
            Matrix.Rotation(rot_x, 4, "X")
            @ Matrix.Rotation(rot_y, 4, "Y")
            @ Matrix.Rotation(rot_z, 4, "Z")
        )

        bl_matrix = ((bl_matrix @ scale_matrix.inverted()) @ rotation_matrix.inverted()) - translation_matrix

    return bl_matrix.inverted().to_translation()


def _create_bbox_data(mod):
    BboxData = namedtuple(
        "BboxData",
        (
            "min_x",
            "min_y",
            "min_z",
            "max_x",
            "max_y",
            "max_z",
            "width",
            "height",
            "depth",
            "dimension",
        ),
    )
    min_length = abs(min(mod.bbox_min.x, mod.bbox_min.y, mod.bbox_min.z))
    max_length = max(abs(mod.bbox_max.x), abs(
        mod.bbox_max.y), abs(mod.bbox_max.z))
    dimension = min_length + max_length

    bbox_data = BboxData(
        min_x=mod.bbox_min.x,
        min_y=mod.bbox_min.y,
        min_z=mod.bbox_min.z,
        max_x=mod.bbox_max.x,
        max_y=mod.bbox_max.y,
        max_z=mod.bbox_max.z,
        width=mod.bbox_max.x - mod.bbox_min.x,
        height=mod.bbox_max.y - mod.bbox_min.y,
        depth=mod.bbox_max.z - mod.bbox_min.z,
        dimension=dimension,
    )

    return bbox_data


def _get_material_hash(mod, mesh, app_id):
    material_hash = None
    if mod.header.version in (153, 156):
        material_hash = mesh.idx_material
    elif mod.header.version == 210 or mod.header.version == 212 or app_id == "umvc3":
        material_name = mod.materials_data.material_names[mesh.idx_material]
        material_hash = crc32(material_name.encode()) ^ 0xFFFFFFFF
    elif mod.header.version == 211:
        material_hash = mod.materials_data.material_hashes[mesh.idx_material]
    return material_hash


def _purge_autofix_leftovers():
    """
    Remove an AlbamTemp left behind by an export that died before cleaning
    up (e.g. a .blend saved after a failure on 0.5.0). Its copies keep their
    original's parent, so they would otherwise be picked up as meshes to
    export; and the collection itself may be excluded from the view layer or
    linked to another scene, which makes apply_transform fail. Dropping the
    whole collection lets move_to_collection create a fresh one.
    """
    temp_collection = bpy.data.collections.get("AlbamTemp")
    if not temp_collection:
        return
    for ob in list(temp_collection.objects):
        delete_ob(ob)
    bpy.data.collections.remove(temp_collection)


@contextmanager
def _autofix_meshes(bl_meshes, enabled):
    # Vertex splitting (one exported vertex per unique attribute
    # combination, see _build_export_vertex_table) and triangulation
    # (see mesh.calc_loop_triangles() in that same function) happen
    # unconditionally at buffer-build time without touching the
    # Blender mesh, so the only "mistake" left to autofix here is an
    # un-applied object transform - which does need a throwaway copy,
    # since applying it is a real mutation.
    if not enabled:
        yield bl_meshes
        return

    duplicates = []
    try:
        for mesh in bl_meshes:
            duplicates.append(_duplicate_mesh_object(mesh))
        move_to_collection(duplicates, "AlbamTemp")
        apply_transform(duplicates)
        yield duplicates
    finally:
        try:
            for ob in duplicates:
                delete_ob(ob)
        finally:
            temp_collection = bpy.data.collections.get("AlbamTemp")
            if temp_collection:
                bpy.data.collections.remove(temp_collection)


@blender_registry.register_export_function(app_id="re0", extension="mod")
@blender_registry.register_export_function(app_id="re1", extension="mod")
@blender_registry.register_export_function(app_id="re5", extension="mod")
@blender_registry.register_export_function(app_id="re6", extension="mod")
@blender_registry.register_export_function(app_id="rev1", extension="mod")
@blender_registry.register_export_function(app_id="rev2", extension="mod")
@blender_registry.register_export_function(app_id="dd", extension="mod")
@blender_registry.register_export_function(app_id="dmc4", extension="mod")
@blender_registry.register_export_function(app_id="dmc4se", extension="mod")
# umvc3 is deliberately absent: .mod geometry round-trips, but the .mrl
# written alongside it does not describe a material this game ships. Every
# one of the 16963 materials in umvc3's own files matches one of 296 distinct
# resource signatures; of the 37 materials exported from the two non-trivial
# models in the serialization dataset, zero do. Export drops the toon
# pipeline the game's look is built on - ttoonmap, ftoonlightcalc,
# cbhalflambert, cbdiffusecolorcorect - and invents fambient/focclusion/
# femission in its place, so the engine would be handed shader permutations
# no shipped content uses. Import is unaffected and stays registered.
#
# Re-register together with the .mrl work, gated on that measurement rather
# than on resource counts: exported signatures should be found in the
# shipped set. See docs on albam-wip's mrl-export-overhaul branch, whose
# bugs 3, 4, 7 and 9 are the same code.
@check_mtfw_shader_group
@check_all_objects_have_materials
# Innermost: check_dds_textures encodes a non-DDS texture in place, so the
# purely structural checks above (a mesh has a material, the material uses
# the MT Framework shader group) run first - no point permanently
# re-encoding a texture as DDS only to then fail the export over something
# unrelated to it.
@check_dds_textures
def export_mod(bl_obj):
    export_settings = bpy.context.scene.albam.export_settings
    asset = bl_obj.albam_asset
    app_id = asset.app_id
    vfiles = []

    ModCls = APPID_CLASS_MAPPER[app_id]
    src_mod = parse(ModCls, asset.original_bytes, app_id)
    dst_mod = ModCls(app_id)
    # Before collecting meshes, so stale copies are not among them.
    _purge_autofix_leftovers()
    # TODO: export options like visibility
    bl_meshes = [c for c in bl_obj.children_recursive if c.type == "MESH"]
    if export_settings.export_visible:
        bl_meshes = [mesh for mesh in bl_meshes if mesh.visible_get()]
    if not bl_meshes:
        raise AlbamCheckFailure(
            "There is no mesh to export",
            details=f"Object '{bl_obj.name}' has no visible mesh children"
            if export_settings.export_visible else
            f"Object '{bl_obj.name}' has no mesh children",
            solution="Unhide the meshes and/or parent them to the exported object "
            f"'{bl_obj.name}', or disable 'Export only visible meshes' if that's hiding them"
        )
    _check_armature_modifiers_target(bl_obj, bl_meshes)
    # #375: the Group/Mesh layout is identical on every mod version (mod_21,
    # mod_153, mod_156), so this check applies to every app_id that reaches
    # this point - verified by parsing every real .mod each game's own local
    # install has: re5 (462 models, 36 with no group 0), dmc4 (5171, 958),
    # re0 (3567, 31), re1 (1177, 16), re6 (5806, 345), rev1 (2349, 439), rev2
    # (2330, 317), dd (3941, 1533), umvc3 (2702, 576) - 27,515 models total,
    # zero mesh/group mismatches anywhere.
    _check_group_ids(src_mod, bl_meshes, app_id)

    with _autofix_meshes(bl_meshes, export_settings.export_autofix) as bl_meshes:
        _serialize_top_level_mod(app_id, bl_meshes, src_mod, dst_mod)
        _init_mod_header(bl_obj, src_mod, dst_mod)

        bone_palettes = _create_bone_palettes(src_mod, bl_obj, bl_meshes)
        bones_data = _serialize_bones_data(
            bl_obj, bl_meshes, src_mod, dst_mod, app_id, bone_palettes)
        if bones_data is not None:
            # Only assign when there is one. Assigning None still *creates* the
            # attribute, and the generated _fetch_instances() guards optional
            # instances with hasattr(), which is true for an attribute holding
            # None - so a model with no armature would crash on write instead of
            # skipping the section it doesn't have.
            dst_mod.bones_data = bones_data
        dst_mod.groups = _serialize_groups(src_mod, dst_mod)
        materials_map, mrl, vtextures = serialize_materials_data(asset, bl_meshes, src_mod, dst_mod)

        meshes_data, vertex_buffer, vertex_buffer_2, index_buffer = (
            _serialize_meshes_data(bl_obj, bl_meshes, src_mod, dst_mod, materials_map, bone_palettes))

    dst_mod.header.num_vertices = sum(m.num_vertices for m in meshes_data.meshes)
    dst_mod.meshes_data = meshes_data
    dst_mod.vertex_buffer = vertex_buffer
    dst_mod.vertex_buffer_2 = vertex_buffer_2
    dst_mod.index_buffer = index_buffer

    offset = dst_mod.size_top_level_
    # A model with no armature has no bones_data section at all (num_bones is
    # what gates it, see the .ksy): real files signal that with a 0 offset
    # rather than an offset pointing at an empty section
    dst_mod.header.offset_bones_data = offset if dst_mod.header.num_bones else 0
    dst_mod.header.offset_groups = offset + dst_mod.bones_data_size_
    dst_mod.header.offset_materials_data = dst_mod.header.offset_groups + dst_mod.groups_size_
    dst_mod.header.offset_meshes_data = dst_mod.header.offset_materials_data + dst_mod.materials_data.size_
    dst_mod.header.offset_vertex_buffer = dst_mod.header.offset_meshes_data + dst_mod.meshes_data.size_
    dst_mod.header.offset_vertex_buffer_2 = dst_mod.header.offset_vertex_buffer + len(vertex_buffer)
    dst_mod.header.offset_index_buffer = dst_mod.header.offset_vertex_buffer_2 + len(vertex_buffer_2)

    dst_mod.header.size_vertex_buffer = len(vertex_buffer)
    dst_mod.header.size_vertex_buffer_2 = len(vertex_buffer_2)
    # num_indices (named num_faces until #252) is the index count, not a face
    # count (see num_triangles below, which is the actual triangle count on a
    # triangle-list version).
    #
    # The 21 formats size their index buffer as num_indices * 2, so num_indices
    # is exactly the number of indices. mod-153 and mod-156 size theirs as
    # (num_indices * 2) - 2, so there it is the index count plus one.
    # Applying the +1 everywhere wrote one index too many on 21: measured
    # against real umvc3 files, num_indices equals the summed mesh index count
    # exactly, and export was producing 205 against 204, 42847 against 42846.
    if dst_mod.header.version in VERSIONS_MOD_21:
        dst_mod.header.num_indices = len(index_buffer) // 2
    else:
        dst_mod.header.num_indices = (len(index_buffer) // 2) + 1
    if dst_mod.header.version not in VERSIONS_USE_TRISTRIPS:
        # num_triangles (named num_edges until #252) was initialised to 0 and
        # never assigned, so every export wrote 0 for it. On a version that indexes triangles as a plain
        # list, the two fields are one relation apart - measured across
        # every model in the serialization dataset, num_indices equals the
        # summed mesh index count and num_triangles is exactly a third of it,
        # which is what the TODO above is pointing at: these are the index
        # count and the triangle count. Deriving it keeps the header
        # self-consistent whatever num_indices ends up being.
        #
        # Left alone on the tristrip versions: there the index count is not
        # three per triangle, num_triangles has no such relation to num_indices in
        # a real file, and recovering the triangle count needs the strip
        # decomposition rather than arithmetic.
        dst_mod.header.num_triangles = dst_mod.header.num_indices // 3
    # The index buffer holds exactly the indices the meshes reference, on
    # every version: (num_indices * 2) - 2 bytes on 153 and 156, given the
    # + 1 above, and num_indices * 2 on 21. Real dmc4 files end exactly
    # where that sized buffer ends, with no trailing index after it.
    # Real 21 files pad the index buffer with zeros to a 4 byte boundary, and
    # size_file counts that padding: an odd index count on re6 ends the
    # buffer at 16690 and the file carries size_file 16692. Only the size
    # needs it, the stream below starts zeroed.
    index_buffer_padding = (
        -len(index_buffer) % 4 if dst_mod.header.version in VERSIONS_MOD_21 else 0)

    final_size = sum((
        offset,
        dst_mod.bones_data_size_,
        dst_mod.groups_size_,
        dst_mod.materials_data.size_,
        dst_mod.meshes_data.size_,
        dst_mod.header.size_vertex_buffer,
        dst_mod.header.size_vertex_buffer_2,
        # No + 4: a real file's size_file stops at the end of the index
        # buffer and does not count the four trailing bytes after it.
        # Measured on umvc3 - a 2056 byte file carries size_file 2052, and a
        # 542808 byte one carries 542804 - while export was writing the full
        # length. size_file only exists on the 21 formats.
        len(index_buffer),
        index_buffer_padding,
    ))

    dst_mod.header.size_file = final_size
    # The file itself is four bytes longer than size_file: real ones carry a
    # zero trailer past it (2056/2052, 542808/542804, 1027148/1027144 on the
    # umvc3 models in the dataset). The + 4 used to live inside final_size,
    # which made the length right and the header wrong.
    stream = KaitaiStream(BytesIO(bytearray(final_size + 4)))
    check_recursive(dst_mod)
    dst_mod._write(stream)

    mod_vf = VirtualFileData(app_id, asset.relative_path, data_bytes=stream.to_byte_array())
    vfiles.append(mod_vf)
    vfiles.extend(vtextures)
    if mrl:
        vfiles.append(mrl)
    return vfiles


def _init_mod_header(bl_obj, src_mod, dst_mod):
    dst_mod_header = dst_mod.ModHeader(_parent=dst_mod, _root=dst_mod._root)
    dst_mod_header.__dict__.update(dict(
        ident=b"MOD\x00",
        version=src_mod.header.version,
        revision=1 if src_mod.header.version != 153 else 0,
        num_bones=0,
        num_meshes=0,
        num_materials=0,
        num_vertices=0,
        num_indices=0,
        num_triangles=0,
        size_vertex_buffer=0,
        num_groups=src_mod.header.num_groups,
        offset_bones_data=0,
        offset_groups=0,
        offset_materials_data=0,
        offset_meshes_data=0,
        offset_vertex_buffer=0,
        offset_index_buffer=0,
    ))

    if dst_mod_header.version in VERSIONS_USE_BONE_PALETTES:
        dst_mod_header.num_bone_palettes = 0
        dst_mod_header.size_vertex_buffer_2 = 0
        dst_mod_header.num_textures = 0
        dst_mod_header.offset_vertex_buffer_2 = 0
    if dst_mod_header.version in (210, 211, 212):
        dst_mod_header.revision = 0
        dst_mod_header.reserved_01 = 0

    dst_mod_header._check()
    dst_mod.header = dst_mod_header
    return dst_mod_header


def _serialize_top_level_mod(app_id, bl_meshes, src_mod, dst_mod):
    SCALE = 100

    bl_bbox = get_model_bounding_box(bl_meshes)
    sphere = get_model_bounding_sphere(bl_meshes)

    dst_mod.bsphere = dst_mod.Vec4(_parent=dst_mod, _root=dst_mod._root)
    dst_mod.bsphere.x = sphere[0] * SCALE
    dst_mod.bsphere.y = sphere[2] * SCALE
    dst_mod.bsphere.z = -sphere[1] * SCALE
    dst_mod.bsphere.w = sphere[3] * SCALE
    dst_mod.bbox_min = dst_mod.Vec4(_parent=dst_mod, _root=dst_mod._root)
    dst_mod.bbox_min.x = bl_bbox.min_x * SCALE
    dst_mod.bbox_min.y = bl_bbox.min_z * SCALE
    dst_mod.bbox_min.z = -bl_bbox.max_y * SCALE
    dst_mod.bbox_min.w = 0  # TODO: research
    dst_mod.bbox_max = dst_mod.Vec4(_parent=dst_mod, _root=dst_mod._root)
    dst_mod.bbox_max.x = bl_bbox.max_x * SCALE
    dst_mod.bbox_max.y = bl_bbox.max_z * SCALE
    dst_mod.bbox_max.z = -bl_bbox.min_y * SCALE
    dst_mod.bbox_max.w = 0  # TODO: research

    dst_mod.model_info = dst_mod.ModelInfo(_parent=dst_mod, _root=dst_mod._root)
    dst_mod.model_info.middist = src_mod.model_info.middist
    dst_mod.model_info.lowdist = src_mod.model_info.lowdist
    dst_mod.model_info.light_group = src_mod.model_info.light_group
    dst_mod.model_info.strip_type = src_mod.model_info.strip_type
    dst_mod.model_info.memory = src_mod.model_info.memory
    dst_mod.model_info.reserved = src_mod.model_info.reserved

    if src_mod.header.version == 153:
        dst_mod.reserved_01 = src_mod.reserved_01
        dst_mod.reserved_02 = src_mod.reserved_02

    if src_mod.header.version == 156:
        dst_mod.rcn_header = dst_mod.RcnHeader(_parent=dst_mod, _root=dst_mod._root)
        dst_mod.reserved_01 = src_mod.reserved_01
        dst_mod.reserved_02 = src_mod.reserved_02
        dst_mod.rcn_header.ptri = src_mod.rcn_header.ptri
        dst_mod.rcn_header.pvtx = src_mod.rcn_header.pvtx
        dst_mod.rcn_header.ptb = src_mod.rcn_header.ptb
        dst_mod.rcn_header.num_tri = 0
        dst_mod.rcn_header.num_vtx = 0
        dst_mod.rcn_header.num_tbl = 0
        dst_mod.rcn_header.parts = 0
        dst_mod.rcn_header.reserved = 0
        dst_mod.rcn_tables = []
        dst_mod.rcn_vertices = []
        dst_mod.rcn_trianlges = []

    if src_mod.header.version in (210, 212) or app_id == "umvc3":
        dst_mod.num_weight_bounds = 0


# What bone_map holds for an animation id no bone answers to. A model can
# never have a bone at index 255 - idx_parent is a u1 and 255 is its "no
# parent" - so the index space has a spare value to say "unmapped".
UNMAPPED_ANIM_ID = 255


# What idx_parent holds for a bone with no parent, and idx_mirror for a bone
# with no mirror. A bone that mirrors *itself* is spelled differently, with its
# own index, and the two are not interchangeable.
NO_PARENT = 255
NO_MIRROR = 255

# Blender works in metres and the format in centimetres, the same factor
# _get_bone_transforms applies to every translation it writes.
BONE_SCALE = 100

# The fourth byte of the bone record is alignment padding, not a field: the
# struct is three u1 then a f4, so the compiler leaves a byte spare. Capcom's
# exporter wrote uninitialised heap into it - its most common value across a
# large sample is 0xCD, which is MSVC's fill for exactly that - so there is
# nothing to carry across and a defined value is written instead.
BONE_RECORD_PADDING = 0


def _derive_parent_ids(armature_ob, num_bones):
    """Each bone's idx_parent, read off the armature's own hierarchy.

    Bones serialize in `armature.data.bones` order, which is the order the rest
    of the export already assumes, so a parent's index is just its position in
    that list.
    """
    bl_bones = armature_ob.data.bones[:num_bones]
    index_of = {bl_bone.name: i for i, bl_bone in enumerate(bl_bones)}
    ids = []
    for bl_bone in bl_bones:
        parent = bl_bone.parent
        if parent is None:
            ids.append(NO_PARENT)
            continue
        if parent.name not in index_of:
            raise AlbamCheckFailure(
                message=f"Bone {bl_bone.name!r} is parented outside the exported skeleton",
                details=(f"its parent {parent.name!r} is not among the first {num_bones} bones, "
                         f"so there is no index to write for it"),
                solution="Re-parent the bone within the model's own skeleton before exporting",
            )
        ids.append(index_of[parent.name])
    return ids


def _derive_furthest_vertex_distances(armature_ob, bl_meshes, num_bones):
    """Each bone's `furthest_vertex_distance`: how far the furthest vertex it influences sits.

    The field is `furthestVertexDistance` in Capcom's own vocabulary, and it is
    zero for a bone nothing skins to. Computed from the live meshes so that
    reshaping geometry or repainting weights moves it, which copying it could
    never do.

    Measured against real shipped files this is exact on most bones, but on a
    real skeleton a meaningful minority land on either side of the shipped
    value by up to about 20% - the game's own value is a maximum over some
    subset of the influenced vertices that has not been identified, so the
    whole set is the closest honest answer. It was observed that this field
    is most likely unused by the game itself, which is why a generous,
    two-sided tolerance is preferable to chasing an exact match.
    """
    bl_bones = armature_ob.data.bones[:num_bones]
    index_of = {bl_bone.name: i for i, bl_bone in enumerate(bl_bones)}
    # Bone rest positions and vertices have to be compared in one space, and the
    # file's is the armature's, scaled the way _get_bone_transforms scales it.
    heads = [Vector(bl_bone.head_local) * BONE_SCALE for bl_bone in bl_bones]
    furthest = [0.0] * len(bl_bones)
    to_armature = armature_ob.matrix_world.inverted()
    for bl_mesh in bl_meshes:
        groups = {g.index: index_of.get(g.name) for g in bl_mesh.vertex_groups}
        if not any(idx is not None for idx in groups.values()):
            continue
        to_bone_space = to_armature @ bl_mesh.matrix_world
        for vertex in bl_mesh.data.vertices:
            position = (to_bone_space @ vertex.co) * BONE_SCALE
            for element in vertex.groups:
                if not element.weight:
                    continue
                bone_index = groups.get(element.group)
                if bone_index is None:
                    continue
                distance = (position - heads[bone_index]).length
                if distance > furthest[bone_index]:
                    furthest[bone_index] = distance
    return furthest


def _derive_mirror_ids(armature_ob, app_id, num_bones, src_mod):
    """Each bone's idx_mirror, resolved from the name the rig carries.

    A rig imported before Mirror Bone existed (0.5.0 and earlier) carries no
    mirror on any bone, which would write every bone as unmirrored. Such a rig
    keeps the source file's mirrors instead; a source with no mirrors at all
    comes out the same either way.
    """
    bl_bones = armature_ob.data.bones[:num_bones]
    if not any(get_mirror(armature_ob.pose.bones[b.name], app_id) for b in bl_bones):
        src_bones = src_mod.bones_data.bones_hierarchy if src_mod.bones_data else []
        return [src_bones[i].idx_mirror if i < len(src_bones) else NO_MIRROR
                for i in range(len(bl_bones))]
    index_of = {bl_bone.name: i for i, bl_bone in enumerate(bl_bones)}
    ids = []
    for bl_bone in bl_bones:
        name = get_mirror(armature_ob.pose.bones[bl_bone.name], app_id)
        if not name:
            ids.append(NO_MIRROR)
            continue
        if name not in index_of:
            raise AlbamCheckFailure(
                message=f"Bone {bl_bone.name!r} names a mirror that is not in the skeleton",
                details=f"its Mirror Bone is {name!r}, which is not one of the exported bones",
                solution="Point Mirror Bone at a bone of this skeleton, or clear it if the "
                         "bone sits on the midline",
            )
        ids.append(index_of[name])
    return ids


def _count_exportable_bones(armature_ob, app_id):
    """How many of the rig's bones belong in the model.

    Animation import gives a bone of its own to the second track in a block that
    keys an id already taken, and names its id "<id>_<n>". Those exist to carry
    animation and are not part of the skeleton the model describes, so they are
    left out. Import appends them, so they sit at the end; if one does not, the
    rest of the export would silently shift every bone index after it, and that
    is an error rather than something to work around.
    """
    kept = 0
    for i, bl_bone in enumerate(armature_ob.data.bones):
        raw = get_anim_retarget(armature_ob.pose.bones[bl_bone.name], app_id)
        if "_" not in raw:
            if kept != i:
                raise AlbamCheckFailure(
                    message=f"Bone {bl_bone.name!r} sits after a bone that only carries animation",
                    details=("bones added by animation import are skipped on export, and they are "
                             "expected at the end of the armature; one earlier in the order would "
                             "shift the index of every bone after it"),
                    solution="Move the bone before any animation-only bone, or delete those bones",
                )
            kept += 1
    return kept


def _derive_anim_map_ids(armature_ob, app_id, num_bones):
    """Each bone's idx_anim_map, read off the rig instead of the source file.

    The id rides on the pose bone (see engines/mtfw/bone.py), put there by
    whichever import built the armature, so a rig carries its own re-targeting
    without the .mod it came from.
    """
    bl_bones = armature_ob.data.bones
    if len(bl_bones) < num_bones:
        raise AlbamCheckFailure(
            message=f"Armature {armature_ob.name!r} has fewer bones than the model expects",
            details=f"the model declares {num_bones} bones, the armature has {len(bl_bones)}",
            solution="Export the armature the model was imported with, without deleting bones",
        )
    ids = []
    for bl_bone in bl_bones[:num_bones]:
        pose_bone = armature_ob.pose.bones[bl_bone.name]
        # Animation import gives a bone of its own to the second track in a
        # block that keys an id already taken, naming it "<id>_<n>"; the id is
        # the part before the "_".
        value = get_anim_retarget(pose_bone, app_id).split("_")[0]
        if not value.isdigit() or int(value) > 255:
            raise AlbamCheckFailure(
                message=f"Bone {bl_bone.name!r} has no usable animation id",
                details=(f"its Anim Retarget is {value!r}, which is not a number in 0-255. "
                         f"Animations address bones by this id, so a bone without one would "
                         f"be invisible to every animation"),
                solution=("Set Anim Retarget on the bone in the Bone tab, or re-import the "
                          "model to have it filled in"),
            )
        ids.append(int(value))
    return ids


# The most bones a model can hold. idx_parent and idx_mirror are each a u1 and
# spend 255 on "none", so 255 is the first index neither can name. num_bones is
# a u2 and is not the limit.
MAX_ADDRESSABLE_BONES = 255


def _check_bone_budget(num_bones):
    if num_bones > MAX_ADDRESSABLE_BONES:
        raise AlbamCheckFailure(
            message=f"The armature has {num_bones} bones, more than the format can address",
            details=(f"a bone refers to its parent and its mirror with one byte each, and "
                     f"255 of the 256 values means \"none\", so no bone past index "
                     f"{MAX_ADDRESSABLE_BONES - 1} can be named by another"),
            solution="Remove bones until the skeleton is within the limit",
        )


def _check_bone_map(bone_map, anim_ids):
    """Every id a bone claims has to lead back to a bone.

    Two bones sharing an id is normal and the map keeps the last of them, so the
    check is that each id resolves at all, not that it resolves to a particular
    bone. What it catches is an id whose slot was never written, which would
    leave an animation targeting that id driving nothing.
    """
    for bone_index, anim_id in enumerate(anim_ids):
        if bone_map[anim_id] == UNMAPPED_ANIM_ID:
            raise AlbamCheckFailure(
                message=f"Bone {bone_index} claims animation id {anim_id}, which maps to nothing",
                details="the table that resolves an animation id to a bone has no entry for it, "
                        "so every animation addressing that id would drive no bone at all",
                solution="Report this: the exported skeleton is inconsistent with itself",
            )


def _build_bone_map(anim_ids):
    """The 256-byte reverse table an .lmt is resolved through: id -> bone index.

    Rebuilt from the ids rather than copied, which is exact: assigning in bone
    order reproduces all 404 re5 models byte for byte. Two bones sharing an id
    is normal rather than a mistake - 280 of those models give a second bone
    the id 0 - and the shipped tables always resolve such an id to the *last*
    bone holding it, which is what overwriting in bone order does.
    """
    bone_map = bytearray([UNMAPPED_ANIM_ID] * 256)
    for bone_index, anim_id in enumerate(anim_ids):
        bone_map[anim_id] = bone_index
    return bytes(bone_map)


def _serialize_bones_data(bl_obj, bl_meshes, src_mod, dst_mod, app_id, bone_palettes=None):
    if bl_obj.type != "ARMATURE":
        return
    export_settings = bpy.context.scene.albam.export_settings
    export_bones = export_settings.export_bones
    bone_magnitudes, bone_transfroms, parent_space_matrix, invert_bind_matix = _get_bone_transforms(
        bl_obj, dst_mod)
    if export_bones:
        # The rig decides how many bones there are, which is what lets one gain
        # bones the file it came from never had.
        dst_mod.header.num_bones = _count_exportable_bones(bl_obj, app_id)
    else:
        dst_mod.header.num_bones = src_mod.header.num_bones
    bones_data = dst_mod.BonesData(_parent=dst_mod, _root=dst_mod._root)
    if export_bones:
        _check_bone_budget(dst_mod.header.num_bones)
        anim_map_ids = _derive_anim_map_ids(bl_obj, app_id, dst_mod.header.num_bones)
        parent_ids = _derive_parent_ids(bl_obj, dst_mod.header.num_bones)
        mirror_ids = _derive_mirror_ids(bl_obj, app_id, dst_mod.header.num_bones, src_mod)
        furthest_vertex = _derive_furthest_vertex_distances(
            bl_obj, bl_meshes, dst_mod.header.num_bones)
        bones_data.bone_map = _build_bone_map(anim_map_ids)
        _check_bone_map(bones_data.bone_map, anim_map_ids)
    else:
        anim_map_ids = parent_ids = mirror_ids = furthest_vertex = None
        bones_data.bone_map = src_mod.bones_data.bone_map
    bones_data.bones_hierarchy = []
    bones_data.parent_space_matrices = []
    bones_data.inverse_bind_matrices = []

    if bone_palettes:
        bones_data.bone_palettes = []
        dst_mod.header.num_bone_palettes = len(bone_palettes)
        for i, bp in enumerate(bone_palettes.values()):
            bone_palette = dst_mod.BonePalette(
                _parent=bones_data, _root=bones_data._root)
            bone_palette.unk_01 = len(bp)
            if len(bp) != 32:
                padding = 32 - len(bp)
                bp = bp + [0] * padding
            bone_palette.indices = bp
            bones_data.bone_palettes.append(bone_palette)
            bone_palette._check()

    for i in range(dst_mod.header.num_bones):
        # Only the branch that copies needs the original, and it is not there to
        # read once the rig has more bones than the file did.
        source_bones = (src_mod.bones_data.bones_hierarchy
                        if src_mod.bones_data is not None else [])
        src_bone = source_bones[i] if i < len(source_bones) else None
        bone = dst_mod.Bone(_parent=bones_data, _root=bones_data._root)
        bone.idx_anim_map = anim_map_ids[i] if export_bones else src_bone.idx_anim_map
        bone.idx_parent = parent_ids[i] if export_bones else src_bone.idx_parent
        bone.idx_mirror = mirror_ids[i] if export_bones else src_bone.idx_mirror
        bone.padding = BONE_RECORD_PADDING if export_bones else src_bone.padding
        bone.furthest_vertex_distance = (
            furthest_vertex[i] if export_bones else src_bone.furthest_vertex_distance)
        if export_bones:
            bone.parent_distance = bone_magnitudes[i]
        else:
            bone.parent_distance = src_bone.parent_distance
        loc = dst_mod.Vec3(_parent=bone, _root=bone._root)
        if export_bones:
            loc.x = bone_transfroms[i].x
            loc.y = bone_transfroms[i].y
            loc.z = bone_transfroms[i].z
        else:
            loc.x = src_bone.location.x
            loc.y = src_bone.location.y
            loc.z = src_bone.location.z
        bone.location = loc

        # TODO: be concise with struct (e.g. array of floats)
        m = dst_mod.Matrix4x4(_parent=bones_data, _root=bones_data._root)
        if export_bones:
            src_m = parent_space_matrix[i]
            m.row_1 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_1.x = src_m[0][0]
            m.row_1.y = src_m[0][1]
            m.row_1.z = src_m[0][2]
            m.row_1.w = src_m[0][3]
            m.row_2 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_2.x = src_m[1][0]
            m.row_2.y = src_m[1][1]
            m.row_2.z = src_m[1][2]
            m.row_2.w = src_m[1][3]
            m.row_3 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_3.x = src_m[2][0]
            m.row_3.y = src_m[2][1]
            m.row_3.z = src_m[2][2]
            m.row_3.w = src_m[2][3]
            m.row_4 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_4.x = src_m[3][0]
            m.row_4.y = src_m[3][1]
            m.row_4.z = src_m[3][2]
            m.row_4.w = src_m[3][3]
        else:
            src_m = src_mod.bones_data.parent_space_matrices[i]
            m.row_1 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_1.x = src_m.row_1.x
            m.row_1.y = src_m.row_1.y
            m.row_1.z = src_m.row_1.z
            m.row_1.w = src_m.row_1.w
            m.row_2 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_2.x = src_m.row_2.x
            m.row_2.y = src_m.row_2.y
            m.row_2.z = src_m.row_2.z
            m.row_2.w = src_m.row_2.w
            m.row_3 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_3.x = src_m.row_3.x
            m.row_3.y = src_m.row_3.y
            m.row_3.z = src_m.row_3.z
            m.row_3.w = src_m.row_3.w
            m.row_4 = dst_mod.Vec4(_parent=m, _root=m._root)
            m.row_4.x = src_m.row_4.x
            m.row_4.y = src_m.row_4.y
            m.row_4.z = src_m.row_4.z
            m.row_4.w = src_m.row_4.w

        # TODO: be concise with struct (e.g. array of floats)
        m2 = dst_mod.Matrix4x4(_parent=bones_data, _root=bones_data._root)
        # Inverse bind matrices are the bind pose itself: a chain bound away from
        # its rest pose records that displacement in these matrices and nowhere
        # else (pl000_03's coat chains are bound 28.8 and 53.0 units off their rest
        # position, with no trace in the skeleton or in the .lmt), so they are
        # carried over rather than recomputed. Only a bone the source file does not
        # have - a rig that gained bones - gets a matrix derived from the armature.
        if export_bones and src_bone is None:
            src_m2 = invert_bind_matix[i]
        else:
            src_m2 = src_mod.bones_data.inverse_bind_matrices[i]
        m2.row_1 = dst_mod.Vec4(_parent=m2, _root=m._root)
        m2.row_2 = dst_mod.Vec4(_parent=m2, _root=m._root)
        m2.row_3 = dst_mod.Vec4(_parent=m2, _root=m._root)
        m2.row_4 = dst_mod.Vec4(_parent=m2, _root=m._root)

        if dst_mod.header.version in VERSIONS_BONES_BBOX_AFFECTED and not export_bones:
            # unapply transforms and apply the ones from the bbox to export
            # TODO: avoid doing this if bbox didn´t change
            src_bbox_data = _create_bbox_data(src_mod)
            dst_bbox_data = _create_bbox_data(dst_mod)
            r1x = round(src_m2.row_1.x - src_bbox_data.dimension + 1, 1)
            r2y = round(src_m2.row_2.y - src_bbox_data.dimension + 1, 1)
            r3z = round(src_m2.row_3.z - src_bbox_data.dimension + 1, 1)
            r4x = src_m2.row_4.x - src_bbox_data.min_x
            r4y = src_m2.row_4.y - src_bbox_data.min_y
            r4z = src_m2.row_4.z - src_bbox_data.min_z

            m2.row_1.x = round(r1x + dst_bbox_data.dimension - 1, 1)
            m2.row_2.y = round(r2y + dst_bbox_data.dimension - 1, 1)
            m2.row_3.z = round(r3z + dst_bbox_data.dimension - 1, 1)
            m2.row_4.x = r4x + dst_bbox_data.min_x
            m2.row_4.y = r4y + dst_bbox_data.min_y
            m2.row_4.z = r4z + dst_bbox_data.min_z
        else:
            if not export_bones or src_bone is not None:
                m2.row_1.x = src_m2.row_1.x
                m2.row_2.y = src_m2.row_2.y
                m2.row_3.z = src_m2.row_3.z
                m2.row_4.x = src_m2.row_4.x
                m2.row_4.y = src_m2.row_4.y
                m2.row_4.z = src_m2.row_4.z
        if export_bones and src_bone is None:
            m2.row_1.x = src_m2[0][0]
            m2.row_1.y = src_m2[0][1]
            m2.row_1.z = src_m2[0][2]
            m2.row_1.w = src_m2[0][3]

            m2.row_2.x = src_m2[1][0]
            m2.row_2.y = src_m2[1][1]
            m2.row_2.z = src_m2[1][2]
            m2.row_2.w = src_m2[1][3]

            m2.row_3.x = src_m2[2][0]
            m2.row_3.y = src_m2[2][1]
            m2.row_3.z = src_m2[2][2]
            m2.row_3.w = src_m2[2][3]

            m2.row_4.w = src_m2[3][3]
            m2.row_4.x = src_m2[3][0]
            m2.row_4.y = src_m2[3][1]
            m2.row_4.z = src_m2[3][2]
        else:
            m2.row_1.y = src_m2.row_1.y
            m2.row_1.z = src_m2.row_1.z
            m2.row_1.w = src_m2.row_1.w

            m2.row_2.x = src_m2.row_2.x
            m2.row_2.z = src_m2.row_2.z
            m2.row_2.w = src_m2.row_2.w

            m2.row_3.x = src_m2.row_3.x
            m2.row_3.y = src_m2.row_3.y
            m2.row_3.w = src_m2.row_3.w

            m2.row_4.w = src_m2.row_4.w

        bones_data.bones_hierarchy.append(bone)
        bones_data.parent_space_matrices.append(m)
        bones_data.inverse_bind_matrices.append(m2)

    bones_data._check()
    return bones_data


def _restore_martix(m):
    restored_matrix = m.copy()
    restored_matrix.inverted()

    location = restored_matrix.to_translation()
    x, y, z = location
    location.x = x * 100
    location.y = z * -100
    location.z = y * 100
    restored_matrix.translation = location
    return restored_matrix.transposed()


def _get_bone_transforms(armature, mod):
    magnitudes = []
    bone_locations = []
    bone_matrices_local = []
    bone_matrices_inverse = []
    for bone in armature.data.bones:
        parent_bone = bone.parent
        if parent_bone:
            parent_space_matrix = parent_bone.matrix_local.inverted() @ bone.matrix_local
            # relative_head_coords = bone.head - parent_bone.head
        else:
            parent_space_matrix = bone.matrix_local
        # inverse space
        # The inverse bind lives in the file's axes too. Bones are built with the
        # joint's own frame now, so the fixed -90X rotation the old vertical bones
        # needed is replaced by the same axis conversion the local matrix uses.
        inverse_space_matrix = _to_file_matrix(bone.matrix_local)
        inverse_translation = inverse_space_matrix.to_translation() * 100
        inverse_space_copy = inverse_space_matrix.copy()
        inverse_space_copy.translation = inverse_translation
        if mod.header.version in VERSIONS_BONES_BBOX_AFFECTED:
            # copied code from _create_bbox_data()
            min_length = abs(min(mod.bbox_min.x, mod.bbox_min.y, mod.bbox_min.z))
            max_length = max(abs(mod.bbox_max.x), abs(
                mod.bbox_max.y), abs(mod.bbox_max.z))
            dimension = min_length + max_length
            # shift the matrix to the bbox space and scale it
            translation_matrix = Matrix.Translation(
                (mod.bbox_min.x, mod.bbox_min.y, mod.bbox_min.z)) - Matrix.Scale(1, 4)
            scale_matrix = Matrix.Scale(dimension, 4)
            ibbox_matrix = inverse_space_copy.inverted()
            ibbox_matrix = ibbox_matrix @ scale_matrix + translation_matrix
            bone_matrices_inverse.append(ibbox_matrix.transposed())
        else:
            bone_matrices_inverse.append(inverse_space_copy.inverted().transposed())

        # The file stores the joint's own frame in its own axes; the armature is in
        # Blender's, where the import puts them as (x, -z, y). Convert both the
        # rotation and the translation back, or every bone but the root lands
        # mirrored across y/z (measured: pl000's bone 2 was written as
        # (0, 0.68, 17.07) for a file that says (0, 17.07, -0.68)).
        local_file = _to_file_matrix(parent_space_matrix)
        parent_translation = local_file.to_translation() * 100
        bone_locations.append(parent_translation)
        # local space
        parent_space_copy = local_file.copy()
        parent_space_copy.translation = parent_translation
        # bone_matrices_local.append(parent_space_matrix.transposed())
        bone_matrices_local.append(parent_space_copy.transposed())

        magnitude = math.sqrt(parent_translation[0]**2 + parent_translation[1]**2 + parent_translation[2]**2)
        magnitudes.append(magnitude)

    return magnitudes, bone_locations, bone_matrices_local, bone_matrices_inverse


def _normalize_uv(uv_x, uv_y):
    """Flip UV for .dds and replace forbidden for half float -0.0 values"""
    uv_y *= -1
    uv_y += 1
    uv_y = 0.0 if uv_y == -0.0 else uv_y
    uv_x = 0.0 if uv_x == -0.0 else uv_x
    return uv_x, uv_y


def _check_uv_range(bl_mesh, vertex_table, layer_index):
    """Refuse a UV layer with a coordinate too large to pack as a half float.

    Every UV slot stores u and the flipped v (1 - v, see _normalize_uv) with
    pack('e', ...), which raises OverflowError from a magnitude of 65520
    (the largest finite half float is 65504; values in between round down
    to it). Packing the layer's most extreme coordinate once tells whether
    any of them overflows, with pack itself as the authority on the limit.
    """
    uvs = vertex_table.uv[layer_index]
    if not uvs:
        return
    u, v = max(uvs.values(), key=lambda uv: max(abs(uv[0]), abs(1 - uv[1])))
    try:
        pack('ee', u, 1 - v)
    except OverflowError:
        layer_name = bl_mesh.data.uv_layers[layer_index].name
        raise AlbamCheckFailure(
            message=f"Mesh {bl_mesh.name!r} has a UV coordinate too large to export",
            details=(f"UV map {layer_name!r} (UV slot {layer_index + 1}) has a vertex at "
                     f"({u}, {v}), the half-float format UVs are stored in only holds "
                     "values up to about 65504"),
            solution="Scale that UV map back into a normal range (close to 0-1) before exporting",
        )


def _create_bone_palettes(src_mod, bl_armature, bl_meshes):
    if src_mod.header.version not in (153, 156):
        return {}
    bone_palette_dicts = []
    MAX_BONE_PALETTE_SIZE = 32

    bone_palette = {'mesh_indices': set(), 'bone_indices': set()}
    for i, mesh in enumerate(bl_meshes):

        mesh_vertex_groups = get_mesh_vertex_groups(mesh)
        bone_indices = {
            bl_armature.pose.bones.find(mesh.vertex_groups[vgi].name)
            for vgi, vertices in mesh_vertex_groups.items() if vertices
        }
        bone_indices = {bi for bi in bone_indices if bi != -1}

        if len(bone_indices) > MAX_BONE_PALETTE_SIZE:
            raise AlbamCheckFailure(
                message=f"Mesh {mesh.name!r} is influenced by too many bones",
                details=(f"its vertex groups reference {len(bone_indices)} distinct bones, "
                         f"the format allows at most {MAX_BONE_PALETTE_SIZE} per mesh"),
                solution=(f"Split the mesh so each piece uses at most {MAX_BONE_PALETTE_SIZE} "
                          "bones, or merge some of its vertex groups"),
            )

        current = bone_palette['bone_indices']
        potential = current.union(bone_indices)
        if len(potential) > MAX_BONE_PALETTE_SIZE:
            bone_palette_dicts.append(bone_palette)
            bone_palette = {'mesh_indices': {i},
                            'bone_indices': set(bone_indices)}
        else:
            bone_palette['mesh_indices'].add(i)
            bone_palette['bone_indices'].update(bone_indices)

    bone_palette_dicts.append(bone_palette)

    final = OrderedDict([(frozenset(bp['mesh_indices']), sorted(bp['bone_indices']))
                        for bp in bone_palette_dicts])

    return final


def _serialize_groups(src_mod, dst_mod):
    groups = []
    for i in range(dst_mod.header.num_groups):
        src_group = src_mod.groups[i]
        g = dst_mod.Group(_parent=dst_mod, _root=dst_mod._root)
        g.group_index = src_group.group_index
        g.reserved = [src_group.reserved[0],
                      src_group.reserved[1],
                      src_group.reserved[2],
                      ]
        g.pos = dst_mod.Vec3(_parent=g, _root=g._root)
        g.pos.x = src_group.pos.x
        g.pos.y = src_group.pos.y
        g.pos.z = src_group.pos.z
        g.radius = src_group.radius

        groups.append(g)
    return groups


def _check_weights(weights, max_weights):
    _weights = []
    i = max_weights - 4
    weights.extend([0] * (max_weights - len(weights)))
    if max_weights in [1, 2]:
        return weights
    _weights.append(round(weights[0] * 32767) / 32767)
    if max_weights == 8:
        _weights.append(round(weights[1] * 255) / 255)
        _weights.append(round(weights[2] * 255) / 255)
        _weights.append(round(weights[3] * 255) / 255)
        _weights.append(round(weights[4] * 255) / 255)
    _weights.append(unpack("e", pack("e", weights[i + 1]))[0])
    _weights.append(unpack("e", pack("e", weights[i + 2]))[0])
    _weights.append(weights[i + 3])
    return _weights


def _check_armature(bl_mesh):
    for modifier in bl_mesh.modifiers:
        if modifier.type == 'ARMATURE' and modifier.object:
            return True
    return False


def _check_armature_modifiers_target(bl_obj, bl_meshes):
    """Every Armature modifier has to deform with the rig being exported.

    Bone palettes are built from the exported armature's bone order, while
    vertex weights are read through the mesh's Armature modifier. If the
    modifier points at another armature, the two orders disagree and export
    fails much later with a bare "ValueError: 29 is not in list" (#335).
    """
    if bl_obj.type != 'ARMATURE':
        return
    for bl_mesh in bl_meshes:
        for modifier in bl_mesh.modifiers:
            if modifier.type != 'ARMATURE' or modifier.object is None:
                continue
            if modifier.object != bl_obj:
                raise AlbamCheckFailure(
                    "A mesh is deformed by a different armature than the one being exported",
                    details=f"Object: {bl_mesh.name}, Armature modifier '{modifier.name}' "
                    f"points to '{modifier.object.name}', exported armature: '{bl_obj.name}'",
                    solution=f"Set the Armature modifier's Object to '{bl_obj.name}'"
                )


def _check_group_ids(src_mod, bl_meshes, app_id):
    """Warn (don't block) when a mesh's Group ID isn't one the source
    model's groups table actually has (#375).

    idx_group ("Group ID", default 0) is written per mesh as-is, while the
    groups table is copied unchanged from the source model
    (_serialize_groups) - nothing keeps the two in sync. 16 of 186 vanilla
    RE5 models have no group 0 at all (Josh's pl0401, em1000/em1001,
    em1100, em1200, em1300, em2100, em2200 and a few effect models), so a
    mesh added to one of those and left at the default ends up referencing
    a group the model doesn't have. Group ID mismatches turn up repeatedly
    in #support behind meshes that vanish or duplicate (invisible teeth, a
    bald Sheva in cutscenes, an invisible cutscene head, double heads) -
    not confirmed as the cause every time, but cheap to flag.

    Only a warning: a mesh with a Group ID outside the table isn't always
    wrong (see #375's discussion), so this never blocks export.
    """
    # header.num_groups is exactly len(src_mod.groups) - the groups property
    # itself only ever reads that many entries - so no slicing is needed here.
    available = {group.group_index for group in src_mod.groups}
    if not available:
        # No groups table at all on this model (e.g. some effect models) -
        # nothing meaningful to compare idx_group against.
        return
    for bl_mesh in bl_meshes:
        custom_properties = bl_mesh.data.albam_custom_properties.get_custom_properties_for_appid(app_id)
        idx_group = custom_properties.idx_group
        if idx_group not in available:
            warnings.warn(
                f"Mesh {bl_mesh.name!r} has Group ID {idx_group}, which isn't one of this "
                f"model's groups. Available Group IDs: {sorted(available)}",
                AlbamExportWarning,
            )


# num_vertices and last_index are each a u2 on every mod version (mod_21,
# mod_153, mod_156). last_index is current_vertex_position (the running
# total across every mesh sharing one vertex block, see no_vf_grouping
# below) plus this mesh's own count minus one, so it overflows when meshes
# add up; num_vertices overflows on its own for a single mesh of exactly
# 65536 vertices, where last_index still fits. Either way Kaitai's
# write_u2le would raise a bare struct.error naming neither the mesh nor
# the field.
MAX_MESH_U2 = 0xFFFF


def _raise_vertex_count_failure(mesh_name, num_vertices, vertex_position):
    if vertex_position:
        details = (f"it starts at vertex index {vertex_position} of a block it shares with "
                   f"the meshes before it of the same vertex format, and its {num_vertices} "
                   f"vertices would take that block past index {MAX_MESH_U2}")
        solution = ("Enable \"Don't group meshes by vertex format\" in the export settings so "
                    "each mesh gets its own vertex block, or split the meshes into smaller pieces")
    else:
        details = (f"it has {num_vertices} vertices after splitting at UV seams and hard "
                   f"edges, the format allows at most {MAX_MESH_U2} per mesh")
        solution = "Split the mesh into smaller pieces"
    raise AlbamCheckFailure(
        message=f"Mesh {mesh_name!r} has too many vertices for the format",
        details=details,
        solution=solution,
    )


def _serialize_meshes_data(bl_obj, bl_meshes, src_mod, dst_mod, materials_map, bone_palettes=None):
    export_settings = bpy.context.scene.albam.export_settings
    app_id = bl_obj.albam_asset.app_id
    dst_mod.header.num_meshes = len(bl_meshes)
    meshes_data = dst_mod.MeshesData(_parent=dst_mod, _root=dst_mod._root)
    meshes_data.meshes = []
    meshes_data.weight_bounds = []

    vertex_buffer = bytearray()
    vertex_buffer_2 = bytearray()
    index_buffer = bytearray()
    bbox_data = _create_bbox_data(dst_mod)
    use_strips = dst_mod.header.version in VERSIONS_USE_TRISTRIPS

    current_vertex_position = 0
    current_vertex_offset = 0
    vertex_offset_accumulated = 0
    current_vertex_offset_2 = 0
    vertex_offset_2_accumulated = 0
    current_vertex_format = None
    total_num_vertices = 0

    index_start = 0
    vertex_base = 0  # unused for now

    for mesh_index, bl_mesh in enumerate(bl_meshes):
        face_padding = 0 if app_id not in ["re5", "dd"] else 2
        mesh = dst_mod.Mesh(_parent=meshes_data, _root=meshes_data._root)
        mesh.indices__enabled = False
        mesh.vertices__enabled = False
        mesh.vertices2__enabled = False
        mesh_bone_palette = None
        mesh_bone_palette_index = None
        if bone_palettes:
            mesh_bone_palette = None
            for bpi, (meshes_indices, bp) in enumerate(bone_palettes.items()):
                if mesh_index in meshes_indices:
                    mesh_bone_palette_index = bpi
                    mesh_bone_palette = bp
                    break
            else:
                raise ValueError(
                    f"Mesh {mesh_index} doesn't have a bone_palette")

        vertex_table = _build_export_vertex_table(bl_mesh)
        vertices, vertices2, vertex_format, vertex_stride, vertex_stride_2, max_bones_per_vertex = (
            _export_vertices(app_id, bl_mesh, mesh,
                             mesh_bone_palette, dst_mod, bbox_data, vertex_table)
        )
        vertex_buffer.extend(vertices.to_byte_array())
        if vertices2:
            vertex_buffer_2.extend(vertices2.to_byte_array())
        if vertex_format != current_vertex_format or export_settings.no_vf_grouping:
            current_vertex_offset = vertex_offset_accumulated
            current_vertex_offset_2 = vertex_offset_2_accumulated
            current_vertex_position = 0
            current_vertex_format = vertex_format

        num_vertices = vertex_table.count
        last_index = current_vertex_position + num_vertices - 1
        if num_vertices > MAX_MESH_U2 or last_index > MAX_MESH_U2:
            _raise_vertex_count_failure(bl_mesh.name, num_vertices, current_vertex_position)

        if use_strips:
            triangles = triangles_list_to_triangles_strip(vertex_table.triangles)
        else:
            triangles = list(chain.from_iterable(vertex_table.triangles))

        triangles = [e + current_vertex_position for e in triangles]
        num_indices = len(triangles)
        if app_id in ["re5", "dd"]:
            # calculate padding for indices
            if ((num_indices * 2) % 4):
                triangles.append(triangles[-1])
                face_padding += 1
            triangles.append(triangles[-1])
            triangles.append(0)

        triangles_ctypes = (ctypes.c_ushort * len(triangles))(*triangles)
        index_buffer.extend(triangles_ctypes)

        # Beware of vertex_format being a string type, overriden below
        custom_properties = bl_mesh.data.albam_custom_properties.get_custom_properties_for_appid(
            app_id)
        if export_settings.force_lod255:
            custom_properties.level_of_detail = 255
        custom_properties.copy_custom_properties_to(mesh)
        if not hasattr(custom_properties, "disp"):
            # Checked against every mesh (132161) in every .mod-156 in the local re5 install:
            # disp is always True, no shipped file ever disables it, so it's no longer a
            # stored/editable custom property there (or on mod-153/dmc4, which shares this
            # property group). Mod21MeshCustomProperties (re0/re1/re6/rev1/rev2/dd/umvc3)
            # still has a real, user-editable disp - copy_custom_properties_to() above already
            # set it, so it must not be clobbered here too.
            mesh.disp = 1

        # TODO: pre-check for no materials
        mesh.idx_material = materials_map[bl_mesh.data.materials[0].name]
        # Back to the numbering the target game reads; everything above this
        # point works in albam's ids.
        mesh.vertex_format = _to_file_vertex_format(app_id, vertex_format)
        mesh.vertex_stride = vertex_stride
        mesh.vertex_stride_2 = vertex_stride_2
        # assert num_vertices == len(vertices_array) // 32
        mesh.num_vertices = num_vertices
        mesh.vertex_position_2 = current_vertex_position
        mesh.vertex_byte_offset = current_vertex_offset
        mesh.index_start = index_start
        mesh.num_indices = num_indices
        mesh.vertex_base = vertex_base
        mesh.vertex_index = current_vertex_position
        mesh.first_index = current_vertex_position
        mesh.last_index = last_index
        mesh.vertex_offset_2 = current_vertex_offset_2
        mesh.idx_bone_palette = mesh_bone_palette_index
        mesh.num_weight_bounds = 1
        if app_id == "umvc3":
            mesh.padding = 0

        # DD original hack, weapon meshes invisible without it
        if export_settings.force_max_num_weights:
            bone_limit = VERTEX_FORMATS_BONE_LIMIT.get(vertex_format)
            if bone_limit == 4 and max_bones_per_vertex < 4:
                max_bones_per_vertex = 4
            elif bone_limit == 8 and max_bones_per_vertex < 5:
                max_bones_per_vertex = 5
        mesh.max_bones_per_vertex = max_bones_per_vertex

        if dst_mod.header.version in (153, 156):
            mesh.reserved2 = 0
            mesh.connective = 0

        mesh._check()
        meshes_data.meshes.append(mesh)
        # The same bone limit and weight encoding `_export_vertices` used, so
        # the weight bound filter agrees with what actually got exported.
        wb_max_bones, wb_half_float = _weight_export_params(dst_mod, vertex_format)
        mesh_weight_bounds = _calculate_weight_bounds(
            bl_obj, bl_mesh, dst_mod, meshes_data, wb_max_bones, wb_half_float)
        meshes_data.weight_bounds.extend(mesh_weight_bounds)
        mesh.num_weight_bounds = len(mesh_weight_bounds)

        current_vertex_position += num_vertices
        vertex_offset_accumulated += (num_vertices * vertex_stride)
        vertex_offset_2_accumulated += (num_vertices * vertex_stride_2)
        index_start += (num_indices + face_padding)
        total_num_vertices += mesh.num_vertices

    if dst_mod.header.version in (153, 156, 211) and app_id != "umvc3":
        meshes_data.num_weight_bounds = len(meshes_data.weight_bounds)
    else:
        dst_mod.num_weight_bounds = len(meshes_data.weight_bounds)

    meshes_data._check()
    return meshes_data, vertex_buffer, vertex_buffer_2, index_buffer


ExportVertexTable = namedtuple(
    "ExportVertexTable",
    ("count", "source_vertex", "normal", "tangent", "uv", "color", "triangles"),
)


def _build_export_vertex_table(bl_mesh, uv_layer_count=4):
    """
    Build a deduplicated, per-corner ("loop") vertex table for exporting
    `bl_mesh`, without creating or mutating any Blender mesh/object.

    The vertex/index buffer formats used by MOD files need one physical
    vertex per unique combination of attributes, same as glTF: GPUs (and
    these formats) require normals/UVs/vertex colors to be constant across a
    vertex, so a Blender vertex shared by two UV islands or a hard edge has
    to become two (or more) exported vertices - otherwise all but one of its
    loops silently lose their attribute values, which is what causes visual
    artifacts around UV seams.

    This mirrors the approach the official glTF exporter uses
    (`primitive_extract.py`): collect one "dot" per mesh loop (its source
    vertex index plus its per-corner attributes), deduplicate identical
    dots, and use the deduplicated dot index as the exported vertex index
    everywhere; only position/weights get looked back up through the dot's
    source vertex index, since those are per-vertex, not per-corner.

    The key deliberately excludes the loop normal: Blender recomputes
    per-loop normals on every `calc_normals_split()`, and even on a
    perfectly smooth surface adjacent loops can come back ~1e-4 apart -
    noise, not an authored discontinuity, but with a normal in the key it's
    enough to force a split on nearly every loop (verified against real game
    data: including normal roughly tripled the vertex count; dropping it
    exactly reproduced the original file's vertex count). That
    noise floor is also well under the 1-byte-per-axis precision the MOD
    normal format itself stores, so it wouldn't be visually meaningful
    even if it were real. UV/vertex-color discontinuities - the actual
    seams this table exists to preserve - don't have this problem.

    `mesh.calc_loop_triangles()` is a read-only, cached triangulation - it
    doesn't touch `mesh.polygons`, so n-gons/quads don't need pre-
    triangulating, and the source mesh is never modified.

    Normals and tangents are taken from the loop that first creates a dot,
    except that a zero-area triangle never gets the last word: Blender has
    no valid normal space for one, so `loop.normal` there is a non-unit
    vector like (0, 0, -0.0039). Source files are full of them - strips are
    stitched with degenerate triangles built from distinct but coincident
    vertices, which survive `strip_triangles_to_triangles_list`'s
    `a != b != c` guard - and a dot shared with a real triangle would
    otherwise inherit whichever garbage came first in loop_triangles order.
    They still count as dots and stay in `triangles`, since dropping them
    changes the vertex count the file expects.
    """
    mesh = bl_mesh.data
    mesh.calc_loop_triangles()

    normals_per_loop = get_normals_per_loop(mesh)
    tangents_per_loop = get_tangents_per_loop(mesh)
    uvs_per_loop = [get_uvs_per_loop(bl_mesh, i) for i in range(uv_layer_count)]
    colors_per_loop = get_colors_per_loop(mesh)

    def dot_key(loop_index):
        vertex_index = mesh.loops[loop_index].vertex_index
        uv_key = tuple(
            tuple(round(x, 6) for x in _fix_nan_uv(*uvs.get(loop_index, (0.0, 0.0))))
            for uvs in uvs_per_loop
        )
        color = tuple(round(x, 6) for x in colors_per_loop.get(loop_index, (0.0, 0.0, 0.0, 0.0)))
        return (vertex_index, uv_key, color)

    dot_index_by_key = {}
    source_vertex = []
    normal = {}
    tangent = {}
    uv = [{} for _ in range(uv_layer_count)]
    color = {}
    triangles = []

    # Dots whose normal/tangent came from a zero-area triangle, and can be
    # replaced by a real one if some other triangle turns out to share them.
    from_degenerate = set()

    for tri in mesh.loop_triangles:
        degenerate = tri.area == 0.0
        tri_dots = []
        for loop_index in tri.loops:
            key = dot_key(loop_index)
            dot_index = dot_index_by_key.get(key)
            if dot_index is None:
                dot_index = len(source_vertex)
                dot_index_by_key[key] = dot_index
                source_vertex.append(key[0])
                normal[dot_index] = normals_per_loop.get(loop_index, (0.0, 0.0, 0.0))
                tangent[dot_index] = tangents_per_loop.get(loop_index, (0.0, 0.0, 0.0))
                if degenerate:
                    from_degenerate.add(dot_index)
                for i, uvs in enumerate(uvs_per_loop):
                    if loop_index in uvs:
                        uv[i][dot_index] = _fix_nan_uv(*uvs[loop_index])
                if loop_index in colors_per_loop:
                    color[dot_index] = colors_per_loop[loop_index]
            elif not degenerate and dot_index in from_degenerate:
                normal[dot_index] = normals_per_loop.get(loop_index, (0.0, 0.0, 0.0))
                tangent[dot_index] = tangents_per_loop.get(loop_index, (0.0, 0.0, 0.0))
                from_degenerate.discard(dot_index)
            tri_dots.append(dot_index)
        triangles.append(tuple(tri_dots))

    # A vertex no triangle references has no loops, so the pass above never
    # sees it. Real files contain them - one mesh of a real model has 344
    # vertices of which 342 are referenced - and dropping them would quietly
    # change the vertex count the file declares. Nothing indexes these, so
    # their attributes don't matter, only that they exist.
    referenced = set(source_vertex)
    for vertex in mesh.vertices:
        if vertex.index in referenced:
            continue
        dot_index = len(source_vertex)
        source_vertex.append(vertex.index)
        normal[dot_index] = tuple(vertex.normal)
        tangent[dot_index] = (0.0, 0.0, 0.0)

    return ExportVertexTable(
        count=len(source_vertex),
        source_vertex=source_vertex,
        normal=normal,
        tangent=tangent,
        uv=uv,
        color=color,
        triangles=triangles,
    )


def _color_to_rgba_bytes(color):
    # source is (unusually) stored/expected as b, g, r, a - preserved from
    # the pre-existing behavior of the function this replaced
    b, g, r, a = color
    return (round(r * 255), round(g * 255), round(b * 255), round(a * 255))


def _export_vertices(app_id, bl_mesh, mesh, mesh_bone_palette, dst_mod, bbox_data, vertex_table):
    SCALE = 100
    weights_per_vertex = get_bone_indices_and_weights_per_vertex(bl_mesh)
    max_bones_per_vertex = max({len(data) for data in weights_per_vertex.values()}, default=0)
    vtx_stream_2 = None
    vtx_stride_2 = 0
    has_vertex_buffer_2 = False
    has_bones = bool(dst_mod.header.num_bones)

    albam_custom_props = bl_mesh.material_slots[0].material.albam_custom_properties
    mod_156_material_props = albam_custom_props.get_custom_properties_for_appid(app_id)

    vertex_count = vertex_table.count
    if dst_mod.header.version in (153, 156):
        vertex_format = int(mod_156_material_props.vtype, 16)
        skin_function = int(mod_156_material_props.func_skin, 16)
        if vertex_format == 0x1 and skin_function == 0x4:
            has_vertex_buffer_2 = True
            vtx_stride_2 = 8
            VertexBuff2Cls = Mod156.Vertex28
        VertexCls = VERTEX_FORMATS_MAPPER[vertex_format]
        vtx_stride = 32
        # vertex_format = max_bones_per_vertex

    elif dst_mod.header.version in (210, 211, 212):
        custom_properties = bl_mesh.data.albam_custom_properties.get_custom_properties_for_appid(app_id)
        try:
            stored_vertex_format = int(getattr(custom_properties, "vertex_format"), 16)
        except (TypeError, ValueError):
            stored_vertex_format = None
        default_vertex_format = DEFAULT_VERTEX_FORMAT_SKIN if has_bones else DEFAULT_VERTEX_FORMAT_NONSKIN
        vertex_format = stored_vertex_format
        if vertex_format not in VERTEX_FORMATS_MAPPER:
            vertex_format = default_vertex_format
        VertexCls = VERTEX_FORMATS_MAPPER.get(vertex_format)
        vtx_stride = VertexCls().size_

    MAX_BONES, weight_half_float = _weight_export_params(dst_mod, vertex_format)
    # It breaks index serealization without clamping
    if max_bones_per_vertex > MAX_BONES:
        max_bones_per_vertex = MAX_BONES
    weights_per_vertex = _process_weights_for_export(
        weights_per_vertex, max_bones_per_vertex=MAX_BONES, half_float=weight_half_float)
    uv_slots_used = (
        vertex_format not in VERTEX_FORMATS_BRIDGE,
        vertex_format in VERTEX_FORMATS_UV2,
        vertex_format in VERTEX_FORMATS_UV3,
        vertex_format in VERTEX_FORMATS_UV4,
    )
    for layer_index, used in enumerate(uv_slots_used):
        if used:
            _check_uv_range(bl_mesh, vertex_table, layer_index)
    vtx_stream = KaitaiStream(
        BytesIO(bytearray(vtx_stride * vertex_count)))
    if has_vertex_buffer_2:
        vtx_stream_2 = KaitaiStream(
            BytesIO(bytearray(8 * vertex_count)))
    bytes_empty = b'\x00\x00'
    for dot_index in range(vertex_table.count):
        vertex = bl_mesh.data.vertices[vertex_table.source_vertex[dot_index]]
        vertex_struct = VertexCls(_parent=mesh, _root=mesh._root)
        if has_vertex_buffer_2:
            vertex_struct_2 = VertexBuff2Cls(_parent=mesh, _root=mesh._root)
            vertex_struct_2.occlusion = dst_mod.Vec4U1(
                _parent=vertex_struct_2, _root=vertex_struct_2._root)
            vertex_struct_2.tangent = dst_mod.Vec4U1(
                _parent=vertex_struct_2, _root=vertex_struct_2._root)
            vertex_struct_2.occlusion.x = 255
            vertex_struct_2.occlusion.y = 255
            vertex_struct_2.occlusion.z = 255
            vertex_struct_2.occlusion.w = 255

            # Tangents
            t = vertex_table.tangent.get(dot_index, (0, 0, 0))
            try:
                vertex_struct_2.tangent.x = round(((t[0] * 0.5) + 0.5) * 255)
                vertex_struct_2.tangent.y = round(((t[2] * 0.5) + 0.5) * 255)
                vertex_struct_2.tangent.z = round(((t[1] * -0.5) + 0.5) * 255)
                vertex_struct_2.tangent.w = 254
            except ValueError:
                vertex_struct_2.tangent.x = 0
                vertex_struct_2.tangent.y = 0
                vertex_struct_2.tangent.z = 0
                vertex_struct_2.tangent.w = 254
        # Position types
        if has_bones:
            if MAX_BONES == 1:
                vertex_struct.position = dst_mod.Vec3S2(
                    _parent=vertex_struct, _root=vertex_struct._root)
            else:
                vertex_struct.position = dst_mod.Vec4S2(
                    _parent=vertex_struct, _root=vertex_struct._root)
        else:
            vertex_struct.position = dst_mod.Vec3(
                _parent=vertex_struct, _root=vertex_struct._root)
        # Normals types
        if dst_mod.header.version in (153, 156) or vertex_format in VERTEX_FORMATS_NORMAL4:
            vertex_struct.normal = dst_mod.Vec4U1(
                _parent=vertex_struct, _root=vertex_struct._root)
        else:
            vertex_struct.normal = dst_mod.Vec3U1(
                _parent=vertex_struct, _root=vertex_struct._root)
            vertex_struct.occlusion = (
                127 if app_id in VERTEX_NORMALS_SIGNED_APPS else 254
            )  # IEF_S8N 1.0 vs U8N 1.0
        # Tangets
        if vertex_format in VERTEX_FORMATS_TANGENT:
            vertex_struct.tangent = dst_mod.Vec4U1(
                _parent=vertex_struct, _root=vertex_struct._root)
            # Tangents
            t = vertex_table.tangent.get(dot_index, (0, 0, 0))
            try:
                if app_id in VERTEX_NORMALS_SIGNED_APPS:
                    # IEF_S8N as well
                    vertex_struct.tangent.x = _encode_s8n(t[0])
                    vertex_struct.tangent.y = _encode_s8n(t[2])
                    vertex_struct.tangent.z = _encode_s8n(t[1] * -1.0)
                    vertex_struct.tangent.w = 127
                else:
                    vertex_struct.tangent.x = round(((t[0] * 0.5) + 0.5) * 255)
                    vertex_struct.tangent.y = round(((t[2] * 0.5) + 0.5) * 255)
                    vertex_struct.tangent.z = round(((t[1] * -0.5) + 0.5) * 255)
                    vertex_struct.tangent.w = 254
            except ValueError:
                vertex_struct.tangent.x = 0
                vertex_struct.tangent.y = 0
                vertex_struct.tangent.z = 0
                vertex_struct.tangent.w = 254
        # UV
        if vertex_format not in VERTEX_FORMATS_BRIDGE:
            vertex_struct.uv = dst_mod.Vec2HalfFloat(
                _parent=vertex_struct, _root=vertex_struct._root)
            uv_x, uv_y = vertex_table.uv[0].get(dot_index, (0, 0))
            uv_x, uv_y = _normalize_uv(uv_x, uv_y)
            vertex_struct.uv.u = pack('e', uv_x)
            vertex_struct.uv.v = pack('e', uv_y)
        # UV2
        if vertex_format in VERTEX_FORMATS_UV2:
            vertex_struct.uv2 = dst_mod.Vec2HalfFloat(
                _parent=vertex_struct, _root=vertex_struct._root)
            if vertex_table.uv[1]:
                uv_x, uv_y = vertex_table.uv[1].get(dot_index, (0, 0))
                uv_x, uv_y = _normalize_uv(uv_x, uv_y)
                vertex_struct.uv2.u = pack('e', uv_x)
                vertex_struct.uv2.v = pack('e', uv_y)
            else:
                vertex_struct.uv2.u = bytes_empty
                vertex_struct.uv2.v = bytes_empty
        # UV3
        if vertex_format in VERTEX_FORMATS_UV3:
            vertex_struct.uv3 = dst_mod.Vec2HalfFloat(
                _parent=vertex_struct, _root=vertex_struct._root)
            if vertex_table.uv[2]:
                uv_x, uv_y = vertex_table.uv[2].get(dot_index, (0, 0))
                uv_x, uv_y = _normalize_uv(uv_x, uv_y)
                vertex_struct.uv3.u = pack('e', uv_x)
                vertex_struct.uv3.v = pack('e', uv_y)
            else:
                vertex_struct.uv3.u = bytes_empty
                vertex_struct.uv3.v = bytes_empty
        # UV4
        if vertex_format in VERTEX_FORMATS_UV4:
            vertex_struct.uv4 = dst_mod.Vec2HalfFloat(
                _parent=vertex_struct, _root=vertex_struct._root)
            if vertex_table.uv[3]:
                uv_x, uv_y = vertex_table.uv[3].get(dot_index, (0, 0))
                uv_x, uv_y = _normalize_uv(uv_x, uv_y)
                vertex_struct.uv4.u = pack('e', uv_x)
                vertex_struct.uv4.v = pack('e', uv_y)
            else:
                vertex_struct.uv4.u = bytes_empty
                vertex_struct.uv4.v = bytes_empty
        # Vertex colors
        if vertex_format in VERTEX_FORMATS_RGBA:
            vertex_struct.rgba = dst_mod.Vec4U1(_parent=vertex_struct, _root=vertex_struct._root)
            c = _color_to_rgba_bytes(vertex_table.color.get(dot_index, (0, 0, 0, 0)))
            vertex_struct.rgba.x = c[0]
            vertex_struct.rgba.y = c[1]
            vertex_struct.rgba.z = c[2]
            vertex_struct.rgba.w = c[3]
        # Vertex Alpha
        if vertex_format in VERTEX_FORMATS_VERTEX_ALPHA:
            vertex_struct.vertex_alpha = 255
        # Set Position
        xyz = (vertex.co[0] * SCALE, vertex.co[1] * SCALE, vertex.co[2] * SCALE)
        xyz = (xyz[0], xyz[2], -xyz[1])  # z-up to y-up
        xyz = _apply_bbox_transforms(
            xyz, dst_mod, bbox_data) if has_bones else xyz
        vertex_struct.position.x = xyz[0]
        vertex_struct.position.y = xyz[1]
        vertex_struct.position.z = xyz[2]
        vertex_struct.position.w = 32767  # might be changed later
        # Set Normals
        norms = vertex_table.normal.get(dot_index, (0, 0, 0))
        try:
            if _uses_packed_normal(app_id, vertex_format):
                word = _encode_scmp3n(norms[0], norms[2], norms[1] * -1.0)
                vertex_struct.normal.x = word & 0xFF
                vertex_struct.normal.y = (word >> 8) & 0xFF
                vertex_struct.normal.z = (word >> 16) & 0xFF
                if hasattr(vertex_struct.normal, "w"):
                    vertex_struct.normal.w = (word >> 24) & 0xFF
                else:
                    vertex_struct.occlusion = (word >> 24) & 0xFF
            elif app_id in VERTEX_NORMALS_SIGNED_APPS:
                vertex_struct.normal.x = _encode_s8n(norms[0])
                vertex_struct.normal.y = _encode_s8n(norms[2])
                vertex_struct.normal.z = _encode_s8n(norms[1] * -1.0)
            else:
                # from [-1, 1] to [0, 255], and clipping bad blender normals
                vertex_struct.normal.x = max(
                    0, min(255, round(((norms[0] * 0.5) + 0.5) * 255)))
                vertex_struct.normal.y = max(
                    0, min(255, round(((norms[2] * 0.5) + 0.5) * 255)))
                vertex_struct.normal.z = max(
                    0, min(255, round(((norms[1] * -0.5) + 0.5) * 255)))
        except ValueError as err:
            if "cannot convert float NaN to integer" in str(err):
                vertex_struct.normal.x = 0
                vertex_struct.normal.y = 0
                vertex_struct.normal.z = 0
            else:
                raise
        # Set Weights
        if dst_mod.header.version in (153, 156) or vertex_format in VERTEX_FORMATS_NORMAL4:
            vertex_struct.normal.w = (127 if app_id in VERTEX_NORMALS_SIGNED_APPS
                                      else 255)  # is this occlusion as well?
        if has_bones:
            if not _check_armature(bl_mesh):
                raise AlbamCheckFailure(
                    "The mesh object has no Armature modifier",
                    details=f"Object: {bl_mesh.name}",
                    solution="Please add Armature modifier and set imported skeleton as Object"
                )
            # applying bounding box constraints
            source_vertex_index = vertex_table.source_vertex[dot_index]
            weights_data = weights_per_vertex.get(source_vertex_index, [])  # bone index, weight value hfloat
            weight_values = [w for _, w in weights_data]
            if not weight_values:
                raise AlbamCheckFailure(
                    "The mesh object has one or more vertices with zero skin weights",
                    details=f"Object: {bl_mesh.name}",
                    solution="Please move a root bone in Pose mode to detect vertices that stand still"
                    " and use weight paint brush to fix them"
                )

            weight_values.extend([0] * (MAX_BONES - len(weight_values)))  # add nulls if less than bone limit
            if mesh_bone_palette:
                bone_indices = [mesh_bone_palette.index(
                    bone_index) for bone_index, _ in weights_data]
            else:
                bone_indices = [bi for bi, _ in weights_data]
            # minmics ingame files pattern if vertex has less than max_bones_per_vertex influences
            bone_indices.extend([bone_indices[0]] * (max_bones_per_vertex - len(bone_indices)))
            # fill other empty bone indices in vertex format range with 0
            bone_indices.extend([0] * (MAX_BONES - len(bone_indices)))
            if vertex_format == 0xdb7da014:  # very strange bridge format
                bone_indices.insert(1, 128)
                bone_indices.insert(3, 128)
            vertex_struct.bone_indices = bone_indices
            if dst_mod.header.version not in (153, 156) and vertex_format not in VERTEX_FORMATS_BRIDGE:
                if MAX_BONES == 2:
                    vertex_struct.bone_indices = [
                        pack('e', bone_indices[0]), pack('e', bone_indices[1])]
                position_w, packed_weights, packed_weights_2 = _encode_half_float_weight_slots(
                    weight_values, MAX_BONES)
                if position_w is not None:
                    vertex_struct.position.w = position_w
                if packed_weights is not None:
                    vertex_struct.weight_values = packed_weights
                if packed_weights_2 is not None:
                    vertex_struct.weight_values2 = packed_weights_2
            else:
                vertex_struct.weight_values = weight_values
        if has_vertex_buffer_2:
            check_recursive(vertex_struct_2)
            vertex_struct_2._write(vtx_stream_2)
        check_recursive(vertex_struct)
        vertex_struct._write(vtx_stream)

    return vtx_stream, vtx_stream_2, vertex_format, vtx_stride, vtx_stride_2, max_bones_per_vertex


def _apply_bbox_transforms(xyz_tuple, dst_mod, bbox_data):
    x, y, z = xyz_tuple

    if dst_mod.header.version in (153, 156):

        x -= dst_mod.bbox_min.x
        x /= (dst_mod.bbox_max.x - dst_mod.bbox_min.x)
        x *= 32767

        y -= dst_mod.bbox_min.y
        y /= (dst_mod.bbox_max.y - dst_mod.bbox_min.y) or 1
        y *= 32767

        z -= dst_mod.bbox_min.z
        z /= (dst_mod.bbox_max.z - dst_mod.bbox_min.z) or 1
        z *= 32767

    elif dst_mod.header.version in (210, 211, 212):
        x -= bbox_data.min_x
        x /= bbox_data.dimension
        x *= 32767

        y -= bbox_data.min_y
        y /= bbox_data.dimension
        y *= 32767

        z -= bbox_data.min_z
        z /= bbox_data.dimension
        z *= 32767

    return (round(x), round(y), round(z))


def _weight_export_params(dst_mod, vertex_format):
    """
    The per-vertex bone limit and weight encoding `_export_vertices` uses
    for `vertex_format`. Shared with the weight bound filter so it mirrors
    whichever branch the exporter actually takes (see issue #253).
    """
    max_bones_per_vertex = VERTEX_FORMATS_BONE_LIMIT.get(vertex_format, 4)
    half_float = (dst_mod.header.version in VERSIONS_MOD_21 and
                  vertex_format not in VERTEX_FORMATS_BRIDGE)
    return max_bones_per_vertex, half_float


def _truncate_and_normalize_weights(influence_list, max_bones_per_vertex):
    """
    Keep a vertex's `max_bones_per_vertex` strongest influences and
    normalize them to sum to 1. Returns (bone_indices, weights), both
    ordered by descending weight.
    """
    # limit max bones
    if len(influence_list) > max_bones_per_vertex:
        influence_list = sorted(
            influence_list, key=lambda t: t[1])[-max_bones_per_vertex:]

    weight_data = {t[0]: t[1] for t in influence_list}
    wd_sorted = {k: v for k, v in sorted(weight_data.items(), key=lambda item: item[1], reverse=True)}
    bone_indices = [bi for bi in wd_sorted.keys()]
    weights = [w for w in wd_sorted.values()]
    # normalize
    total_weight = sum(weights)
    if total_weight:
        weights = [round((w / total_weight), 4) for w in weights]
    return bone_indices, weights


def _process_vertex_weights(influence_list, max_bones_per_vertex, half_float):
    """
    The (bone_index, weight) pairs `_export_vertices` serializes for a
    single vertex, or None when the byte path is left with nothing to write.
    """
    bone_indices, weights = _truncate_and_normalize_weights(
        influence_list, max_bones_per_vertex)
    if half_float:
        weights = _check_weights(weights, max_bones_per_vertex)
    else:
        # can't have zero values
        weights = [round(w * 255) or 1 for w in weights]
        if not weights:
            # XXX vertex_position_2 research, beware
            return None
        # correct precision
        excess = sum(weights) - 255
        if excess:
            max_index, _ = max(enumerate(weights), key=lambda p: p[1])
            weights[max_index] -= excess

    return list(zip(bone_indices, weights))


def _encode_half_float_weight_slots(weight_values, max_bones_per_vertex):
    """
    Encode a vertex's weights into the fields the mod-21 non-bridge vertex
    formats serialize: (position.w, weight_values, weight_values2), each
    None for a slot group the format doesn't carry. The last slot is never
    written: the game reconstructs it as one minus the rest, the way
    `_get_weights` does on import.
    """
    match max_bones_per_vertex:
        case 2:
            return round(weight_values[0] * 32767), None, None
        case 4:
            return (round(weight_values[0] * 32767),
                    [pack("e", weight_values[1]), pack("e", weight_values[2])],
                    None)
        case 8:
            return (round(weight_values[0] * 32767),
                    [round(weight_values[i] * 255) for i in range(1, 5)],
                    [pack("e", weight_values[5]), pack("e", weight_values[6])])
    return None, None, None


def _reconstruct_half_float_weights(weight_values, max_bones_per_vertex):
    """
    The weight each slot ends up with once a vertex encoded by
    `_encode_half_float_weight_slots` is read back, per format, exactly the
    way `_get_weights` reconstructs it. Every one of these formats derives
    its last slot from the remainder rather than a written field, and a
    1-weight format has no weight field at all, so its single slot is a
    full weight.
    """
    if max_bones_per_vertex == 1:
        return [1.0]
    position_w, packed_weights, packed_weights_2 = _encode_half_float_weight_slots(
        weight_values, max_bones_per_vertex)
    weights = [position_w / 32767]
    if max_bones_per_vertex == 8:
        weights.extend(w / 255 for w in packed_weights)
        weights.extend(unpack("e", w)[0] for w in packed_weights_2)
        weights.append(1.0 - sum(weights))
    elif max_bones_per_vertex == 4:
        weights.extend(unpack("e", w)[0] for w in packed_weights)
        weights.append(round(1.0 - sum(weights), 3))
    else:
        weights.append(1.0 - weights[0])
    return weights


def _bones_with_exported_weight(influence_list, max_bones_per_vertex, half_float):
    """
    The bone indices the exported vertex data really skins a vertex to.

    A vertex counts towards a bone's weight bound exactly when the game
    ends up with a non-zero weight for that bone, so this runs the
    exporter's own truncate/normalize/quantize and then reads the result
    back the way `_get_weights` does, instead of testing the raw
    vertex-group weight: normalizing can lift a weight far below one
    quantization step into a substantial exported one, and quantizing can
    drop a small one to nothing (see issue #253).
    """
    weights_data = _process_vertex_weights(
        influence_list, max_bones_per_vertex, half_float)
    if not weights_data:
        return set()
    if not half_float:
        return {bone_index for bone_index, weight in weights_data if weight > 0}

    weight_values = [w for _, w in weights_data]
    weight_values.extend([0] * (max_bones_per_vertex - len(weight_values)))
    reconstructed = _reconstruct_half_float_weights(weight_values, max_bones_per_vertex)
    return {
        bone_index
        for (bone_index, _), weight in zip(weights_data, reconstructed)
        if weight > 0
    }


def _process_weights_for_export(weights_per_vertex, max_bones_per_vertex=4, half_float=False):
    """
    Given a dict `weights_per_vertex` with vertex_indices as keys and
    a list of tuples (bone_index, weight_value), iterate over values
    and process them to make them mtframework friendly:
    1) Limit bone weights: keep only up to `max_bones` elements, discarding the pairs that have the
       lowest inflUENCE. This is actually a limitation in albam for lack of
       understanding on how the engine treats vertices with more than 4 bone influencing it
    2) Normalize weights: make all weights sum up 1
    3) float to byte: convert the (-1.0, 1.0) to (0, 255)
    """
    # TODO: move to mtframework.utils
    new_weights_per_vertex = {}
    for vertex_index, influence_list in weights_per_vertex.items():
        weights_data = _process_vertex_weights(
            influence_list, max_bones_per_vertex, half_float)
        if weights_data is None:
            continue
        new_weights_per_vertex[vertex_index] = weights_data

    return new_weights_per_vertex


def _calculate_weight_bounds(bl_obj, bl_mesh, dst_mod, meshes_data, max_bones_per_vertex, half_float):
    unsorted_weight_bounds = []
    if bl_obj.type != "ARMATURE":
        weight_bound = _set_static_mesh_weight_bounds(
            dst_mod, bl_mesh, meshes_data)
        unsorted_weight_bounds.append(weight_bound)
    else:
        mesh_vertex_groups = get_mesh_vertex_groups(bl_mesh)
        weights_per_vertex = get_bone_indices_and_weights_per_vertex(bl_mesh)
        vertices_per_bone = {}
        for vertex_index, influence_list in weights_per_vertex.items():
            for bone_index in _bones_with_exported_weight(
                    influence_list, max_bones_per_vertex, half_float):
                vertices_per_bone.setdefault(bone_index, set()).add(vertex_index)
        for vg in bl_mesh.vertex_groups:
            weight_bound = _calculate_vertex_group_weight_bound(
                mesh_vertex_groups, bl_obj, vg, dst_mod, meshes_data, vertices_per_bone,
            )
            if weight_bound:
                unsorted_weight_bounds.append(weight_bound)
    return sorted(unsorted_weight_bounds, key=lambda x: x.bone_id)


def _set_static_mesh_weight_bounds(dst_mod, bl_mesh_ob, meshes_data):
    bl_mesh = bl_mesh_ob.data
    wb = dst_mod.WeightBound(_parent=meshes_data, _root=meshes_data._root)
    bsphere = dst_mod.Vec4(_parent=wb, _root=wb._root)

    bbox_min = dst_mod.Vec4(_parent=wb, _root=wb._root)
    min_x = min((v.co[0] for v in bl_mesh.vertices))
    min_y = min((v.co[1] for v in bl_mesh.vertices))
    min_z = min((v.co[2] for v in bl_mesh.vertices))
    bbox_min.w = 0

    bbox_max = dst_mod.Vec4(_parent=wb, _root=wb._root)
    max_x = max((v.co[0] for v in bl_mesh.vertices))
    max_y = max((v.co[1] for v in bl_mesh.vertices))
    max_z = max((v.co[2] for v in bl_mesh.vertices))

    length_x = (max_x - min_x) / 2
    length_y = (max_y - min_y) / 2
    length_z = (max_z - min_z) / 2

    center_x = (min_x + max_x) / 2
    center_y = (min_y + max_y) / 2
    center_z = (min_z + max_z) / 2
    center = (center_x, center_y, center_z)
    radius = max(map(lambda vertex: get_dist(
        center, vertex.co[:]), bl_mesh.vertices))
    bsphere_export = (center_x * 100, center_z * 100, -
                      center_y * 100, radius * 100)

    bsphere.x = center_x * 100
    bsphere.y = center_z * 100
    bsphere.z = -center_y * 100
    bsphere.w = radius * 100

    # bbox_min_export = (min_x * 100, min_z * 100, -max_y * 100, 0.0)
    bbox_min.x = min_x * 100
    bbox_min.y = min_z * 100
    bbox_min.z = -max_y * 100
    bbox_min.w = 0.0

    # bbox_max_export = (max_x * 100, max_z * 100, -min_y * 100, 0.0)
    bbox_max.x = max_x * 100
    bbox_max.y = max_z * 100
    bbox_max.z = -min_y * 100
    bbox_max.w = 0.0

    oabb = dst_mod.Matrix4x4(_parent=wb, _root=wb._root)
    oabb.row_1 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_2 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_3 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_4 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_1.x = 1
    oabb.row_1.y = 0
    oabb.row_1.z = 0
    oabb.row_1.w = 0
    oabb.row_2.x = 0
    oabb.row_2.y = 1
    oabb.row_2.z = 0
    oabb.row_2.w = 0
    oabb.row_3.x = 0
    oabb.row_3.y = 0
    oabb.row_3.z = 1
    oabb.row_3.w = 0
    # TODO: dimension/length is wrongly calculated in vertex groups?
    oabb.row_4.x = bsphere_export[0]
    oabb.row_4.y = bsphere_export[1]
    oabb.row_4.z = bsphere_export[2]
    oabb.row_4.w = 1

    oabb_dimension = dst_mod.Vec4(_parent=wb, _root=wb._root)
    # TODO: dimension/length is wrongly calculated in vertex groups?
    oabb_dimension.x = length_x * 100
    oabb_dimension.y = length_z * 100
    oabb_dimension.z = length_y * 100
    oabb_dimension.w = 0

    padding = dst_mod.Vec3(_parent=wb, _root=wb._root)
    padding.x = 0.0
    padding.y = 0.0
    padding.z = 0.0

    wb.bone_id = 255  # since it's static
    wb.padding = padding
    wb.bsphere = bsphere
    wb.bbox_min = bbox_min
    wb.bbox_max = bbox_max
    wb.oabb = oabb
    wb.oabb_dimension = oabb_dimension

    wb._check()
    return wb


def _calculate_vertex_group_weight_bound(
    mesh_vertex_groups, armature, vertex_group, dst_mod, meshes_data, vertices_per_bone,
):
    bone_index = armature.pose.bones.find(vertex_group.name)
    exported_vertices = vertices_per_bone.get(bone_index, ())

    vertices_in_group = [
        v for v in mesh_vertex_groups.get(vertex_group.index, ())
        if v.index in exported_vertices
    ]

    if not vertices_in_group:
        return

    pose_bone = armature.pose.bones[bone_index]
    pose_bone_matrix = Matrix.Translation(pose_bone.head).inverted()

    vertices_in_group_bone_space = [
        pose_bone_matrix @ v.co for v in vertices_in_group]

    min_x = min((v[0] for v in vertices_in_group_bone_space))
    min_y = min((v[1] for v in vertices_in_group_bone_space))
    min_z = min((v[2] for v in vertices_in_group_bone_space))
    max_x = max((v[0] for v in vertices_in_group_bone_space))
    max_y = max((v[1] for v in vertices_in_group_bone_space))
    max_z = max((v[2] for v in vertices_in_group_bone_space))

    length_x = (max_x - min_x) / 2
    length_y = (max_y - min_y) / 2
    length_z = (max_z - min_z) / 2

    center_x = (min_x + max_x) / 2
    center_y = (min_y + max_y) / 2
    center_z = (min_z + max_z) / 2
    center = (center_x, center_y, center_z)
    radius = max(map(lambda vertex: get_dist(
        center, vertex[:]), vertices_in_group_bone_space))
    bsphere_export = (center_x * 100, center_z * 100, -
                      center_y * 100, radius * 100)

    bbox_min_export = (min_x * 100, min_z * 100, -max_y * 100, 0.0)
    bbox_max_export = (max_x * 100, max_z * 100, -min_y * 100, 0.0)

    # TODO: calculate oabb
    # I spotted disappearing meshes (e.g. hands) in some cut-scenes (re5-> "The Wetlands")
    # References:
    # - https://github.com/patmo141/object_bounding_box
    # - https://github.com/AsteriskAmpersand/Mod3-MHW-Importer/tree/master/boundingbox
    # thanks to AsteriskAmpersand for math help
    oabb_export = [
        1, 0, 0, 0,
        0, 1, 0, 0,
        0, 0, 1, 0,
        bsphere_export[0], bsphere_export[1], bsphere_export[2], 1
    ]

    oabb_dimension_export = (
        length_x * 100, length_z * 100, length_y * 100, 0.0)

    wb = dst_mod.WeightBound(_parent=meshes_data, _root=meshes_data._root)

    bsphere = dst_mod.Vec4(_parent=wb, _root=wb._root)
    bsphere.x = bsphere_export[0]
    bsphere.y = bsphere_export[1]
    bsphere.z = bsphere_export[2]
    bsphere.w = bsphere_export[3]

    bbox_min = dst_mod.Vec4(_parent=wb, _root=wb._root)
    bbox_min.x = bbox_min_export[0]
    bbox_min.y = bbox_min_export[1]
    bbox_min.z = bbox_min_export[2]
    bbox_min.w = bbox_min_export[3]

    bbox_max = dst_mod.Vec4(_parent=wb, _root=wb._root)
    bbox_max.x = bbox_max_export[0]
    bbox_max.y = bbox_max_export[1]
    bbox_max.z = bbox_max_export[2]
    bbox_max.w = bbox_max_export[3]

    oabb = dst_mod.Matrix4x4(_parent=wb, _root=wb._root)
    oabb.row_1 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_2 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_3 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_4 = dst_mod.Vec4(_parent=oabb, _root=oabb._root)
    oabb.row_1.x = oabb_export[0]
    oabb.row_1.y = oabb_export[1]
    oabb.row_1.z = oabb_export[2]
    oabb.row_1.w = oabb_export[3]
    oabb.row_2.x = oabb_export[4]
    oabb.row_2.y = oabb_export[5]
    oabb.row_2.z = oabb_export[6]
    oabb.row_2.w = oabb_export[7]
    oabb.row_3.x = oabb_export[8]
    oabb.row_3.y = oabb_export[9]
    oabb.row_3.z = oabb_export[10]
    oabb.row_3.w = oabb_export[11]
    oabb.row_4.x = oabb_export[12]
    oabb.row_4.y = oabb_export[13]
    oabb.row_4.z = oabb_export[14]
    oabb.row_4.w = oabb_export[15]

    oabb_dimension = dst_mod.Vec4(_parent=wb, _root=wb._root)
    oabb_dimension.x = oabb_dimension_export[0]
    oabb_dimension.y = oabb_dimension_export[1]
    oabb_dimension.z = oabb_dimension_export[2]
    oabb_dimension.w = 0.0

    padding = dst_mod.Vec3(_parent=wb, _root=wb._root)
    padding.x = 0.0
    padding.y = 0.0
    padding.z = 0.0

    wb.bone_id = bone_index
    wb.padding = padding
    wb.bsphere = bsphere
    wb.bbox_min = bbox_min
    wb.bbox_max = bbox_max
    wb.oabb = oabb
    wb.oabb_dimension = oabb_dimension

    wb._check()
    return wb


def _duplicate_mesh_object(src_obj):
    """
    A plain, independent copy of `src_obj` (own object + own mesh
    datablock), so autofix's apply_transform can mutate it without touching
    the user's original object.
    """
    dst_obj = src_obj.copy()
    dst_obj.data = src_obj.data.copy()
    bpy.context.collection.objects.link(dst_obj)
    return dst_obj


@blender_registry.register_custom_properties_mesh("mod_156_mesh", ("re5", "dmc4"))
@blender_registry.register_blender_prop
class Mod156MeshCustomProperties(bpy.types.PropertyGroup):
    vdecl_enum = bpy.props.EnumProperty(
        name="",
        description="",
        items=[
            ("0x0", "VDECL_SKIN", "", 1),
            ("0x1", "VDECL_NONSKIN", "", 2),
            ("0x2", "VDECL_SKINEX", "", 3),
            ("0x3", "VDECL_FILTER", "", 4),
            ("0x4", "VDECL_FILTER2", "", 5),
            ("0x5", "VDECL_SKIN_BASE", "", 6),
            ("0x6", "VDECL_NONSKIN_BASE", "", 7),
            ("0x7", "VDECL_SKINEX_BASE", "", 8),
            ("0x8", "VDECL_NONSKIN_COL", "", 9),
            ("0x9", "VDECL_NONSKIN_COLEX", "", 10),
            ("0xa", "VDECL_SHAPE_BASE", "", 11),
            ("0xb", "VDECL_SHAPE", "", 12),
            ("0xc", "VDECL_SKIN_COL", "", 13),
            ("0xd", "VDECL_MATERIAL", "", 14),
            ("0xe", "VDECL_SKINSO", "", 15),
            ("0xf", "VDECL_I2GLINE", "", 16),
            ("0x10", "VDECL_NUM", "", 17),
        ],
        default="0x0",
        options=set()
    )
    level_of_detail: bpy.props.IntProperty(name="Level of Detail", default=255, options=set())  # noqa: F821
    idx_group: bpy.props.IntProperty(name="Group ID", default=0, options=set())  # noqa: F821
    alpha_priority: bpy.props.IntProperty(name="Alpha Transparency Priority",
                                          default=0, options=set())  # noqa: F821
    shape: bpy.props.BoolProperty(name="Shape", default=0, options=set())   # noqa: F821
    reserved2_flag_1: bpy.props.BoolProperty(name="Reserved 1", default=0, options=set())  # noqa: F821
    reserved2_flag_2: bpy.props.BoolProperty(name="Reserved 2", default=0, options=set())  # noqa: F821
    env: bpy.props.BoolProperty(name="Environment", default=1, options=set())  # noqa: F821
    refrect: bpy.props.BoolProperty(name="Reflect", default=1, options=set())  # noqa: F821
    shadow_cast: bpy.props.BoolProperty(name="Cast Shadow", default=1, options=set())  # noqa: F821
    shadow_receive: bpy.props.BoolProperty(name="Receive Shadow", default=1, options=set())  # noqa: F821
    sort: bpy.props.BoolProperty(name="Sorting", default=0, options=set())  # noqa: F821
    vdeclbase: vdecl_enum
    vdecl: vdecl_enum
    rcn_base: bpy.props.IntProperty(name="RCN Base", default=0, options=set())  # noqa: F821
    boundary: bpy.props.IntProperty(name="Boundary", default=0, options=set())  # noqa: F821

    # FIXME: dedupe
    def copy_custom_properties_to(self, dst_obj):
        for attr_name in self.__annotations__:
            if type(getattr(self, attr_name)) is str:
                setattr(dst_obj, attr_name, int(getattr(self, attr_name), 16))
            else:
                setattr(dst_obj, attr_name, getattr(self, attr_name))

    # FIXME: dedupe
    def copy_custom_properties_from(self, src_obj):
        for attr_name in self.__annotations__:
            try:
                setattr(self, attr_name, getattr(src_obj, attr_name))
            except TypeError:
                setattr(self, attr_name, hex(getattr(src_obj, attr_name)))


VERTEX_FORMATS_LABELS = {
    0x4325a03e: "NonSkinTBN_4M",  # shape keys not implemented yet
    0xa14e003c: "NonSkinBCA",
    0x2082f03b: "NonSkinBLA",
    0xc66fa03a: "NonSkinBA",
    0xd1a47038: "NonSkinBL",
    0x207d6037: "NonSkinBC",
    0xa7d7d036: "NonSkinB",
    0x37a4e035: "NonSkinTBNLA",
    0xb6681034: "NonSkinTBNCA",
    0x9399c033: "NonSkinTBCA",
    0x12553032: "NonSkinTBLA",
    0x747d1031: "NonSkinTBNA",
    0x63b6c02f: "NonSkinTBNL",
    0x926fd02e: "NonSkinTBNC",
    0xafa6302d: "NonSkinTBA",
    0x5e7f202c: "NonSkinTBN",
    0xb86de02a: "NonSkinTBL",
    0x49b4f029: "NonSkinTBC",
    0xd8297028: "NonSkinTB",
    0xcbcf7027: "SkinTBNLA8wt",
    0xd84e3026: "SkinTBC8wt",
    0x75c3e025: "SkinTBN8wt",
    0xbb424024: "SkinTB8wt",
    0x64593023: "SkinTBNLA4wt",
    0x77d87022: "SkinTBC4wt",
    0xdA55a021: "SkinTBN4wt",
    0x14d40020: "SkinTB4wt",
    0xb392101f: "SkinTBNLA2wt",
    0xa013501e: "SkinTBC2wt",
    0xd9e801d: "SkinTBN2wt",
    0xc31f201c: "SkinTB2wt",
    0xd877801b: "SkinTBNLA1wt",
    0xcbf6c01a: "SkinTBC1wt",
    0x667b1019: "SkinTBN1wt",
    0xa8fab018: "SkinTB1wt",
    0x2f55c03d: "SkinOTB_4WT_4M",  # shape keys are not implemented yet
    0xa320c016: "SkinBridge8wt",
    0xcb68015: "SkinBridge4wt",
    0xdb7da014: "SkinBridge2wt",
    0xb0983013: "SkinBridge1wt",
}

vertex_format_enum_items = [
    (
        hex(key),  # value
        label,     # label
        f"{label} ({hex(key)})",  # description
        idx
    )
    for idx, (key, label) in enumerate(VERTEX_FORMATS_LABELS.items())
]


@blender_registry.register_custom_properties_mesh("mod_21_mesh",
                                                  ("re0", "re1", "re6", "rev1", "rev2", "dd",
                                                   "umvc3", "dmc4se"))
@blender_registry.register_blender_prop
class Mod21MeshCustomProperties(bpy.types.PropertyGroup):
    level_of_detail: bpy.props.IntProperty(name="Level of Detail", default=255, options=set())  # noqa: F821
    draw_mode: bpy.props.IntProperty(name="Draw Mode", default=0, options=set())  # noqa: F821  TODO: b12
    idx_group: bpy.props.IntProperty(name="Group ID", default=0, options=set())  # noqa: F821
    disp: bpy.props.BoolProperty(name="Display Mesh in Game", default=1, options=set())  # noqa: F821
    shape: bpy.props.BoolProperty(name="Shape", default=0, options=set())  # noqa: F821
    sort: bpy.props.BoolProperty(name="Sorting", default=0, options=set())  # noqa: F821
    alpha_priority: bpy.props.IntProperty(name="Alpha Transparency Priority",  # noqa: F821
                                          default=0, options=set())  # TODO b8
    topology: bpy.props.IntProperty(name="Topology", default=0, options=set())  # noqa: F821  TODO b6
    binormal_flip: bpy.props.BoolProperty(name="Binormal Flip", default=0, options=set())  # noqa: F821
    bridge: bpy.props.BoolProperty(name="Bridge Geometry", default=0, options=set())  # noqa: F821
    bone_id_start: bpy.props.IntProperty(name="Bone ID Start", default=0, options=set())  # noqa: F821
    connect_id: bpy.props.IntProperty(name="Connect ID", default=0, options=set())  # noqa: F821
    boundary: bpy.props.IntProperty(name="Boundary", default=0, options=set())  # noqa: F821
    #  vertex_format: bpy.props.StringProperty(name="Vertex Format", options=set())  # noqa: F821
    vertex_format: bpy.props.EnumProperty(
        name="Vertex Format",  # noqa: F821
        description="Vertex format (MT Framework)",
        items=vertex_format_enum_items,
        options=set()
    )

    # FIXME: dedupe
    def copy_custom_properties_to(self, dst_obj):
        for attr_name in self.__annotations__:
            setattr(dst_obj, attr_name, getattr(self, attr_name))

    # FIXME: dedupe
    def copy_custom_properties_from(self, src_obj):
        for attr_name in self.__annotations__:
            try:
                setattr(self, attr_name, getattr(src_obj, attr_name))
            except TypeError:
                pass
                # print(f"Type mismatch {attr_name}, {src_obj}")
