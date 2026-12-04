from io import BytesIO
from kaitaistruct import KaitaiStream
import bpy
from mathutils import Vector
import math
import re
import struct
import warnings
from ...registry import blender_registry
from ...vfs import VirtualFile, VirtualFileData
from ...lib.blender import material_uses_nodes
from ...lib.misc import chunks
from ...exceptions import AlbamCheckFailure, AlbamExportWarning
from .structs.re4_uhd_bin import Re4UhdBin
from .material import build_blender_materials
from .textures import TextureExport


# Bones are stored as LOCAL offsets from parent in millimeters (confirmed via debug:
# bone_000 raw_y=1140 = 1.14m hip height, bone_004 accumulated = 1.65m chest).
GLOBAL_SCALE = 0.001  # same raw unit as vertex positions
GLOBAL_NORMAL_FIX_EXTENDED = 545460800000
GLOBAL_NORMAL_FIX_REDUCED = 16384

# Header layout. The format allows 0x40, 0x50 and 0x60 headers - a 0x40 one
# stops before the four trailing offsets, a 0x50 one is exactly those four
# present and a 0x60 one adds 16 bytes of padding nothing reads - and
# offset_bones doubles as the header's own size.
HEADER_SIZE = 0x60
BONE_SIZE = 16
WEIGHT_SIZE = 8
BONE_PAIR_LINE_SIZE = 8
VEC3_SIZE = 12
UV_SIZE = 8
RGBA_SIZE = 4
INDEX_SIZE = 2
MATERIAL_SIZE = 24

# The flags word at 0x20. 0x80000000 is set on every mesh .bin and on nothing
# else, which is what tells a mesh apart from the camera and lighting data
# that share the extension.
BIN_FLAGS_OFFSET = 0x20
BIN_FLAG_IS_MESH = 0x80000000
BIN_FLAG_VERTEX_COLORS = 0x40000000
BIN_FLAG_ALT_NORMALS = 0x20000000
BIN_FLAG_ADJACENCY = 0x00000200
BIN_FLAG_BONEPAIRS = 0x00000100

# Build stamps, shipped as exactly these two values: the first where the
# bonepair and adjacency blocks are present, the second where they are not.
VERSION_FLAGS_WITH_TAGS = 0x20030818
VERSION_FLAGS_PLAIN = 0x20010801
# unk_01 goes in step with the build stamp: measured across 184 shipped mesh
# .bin files in 8 character archives, every tagged file pairs
# VERSION_FLAGS_WITH_TAGS with 0x50 and every untagged one pairs
# VERSION_FLAGS_PLAIN with 0, without exception.
UNK_01_WITH_TAGS = 0x50
UNK_01_PLAIN = 0

NO_PARENT = 0xFF
NO_TEXTURE = 0xFF
# What Blender appends to a name already taken in the same datablock - see
# _claimed_id.
BLENDER_NAME_SUFFIX = re.compile(r"\.\d{3}$")
MAX_BONE_INFLUENCES = 3
# Both counts are u2, so a model cannot state more corners than this.
MAX_VERTICES = 0xFFFF
# A morph delta is an s2, pre-multiplied by 2 ** vertex_scale.
MORPH_DELTA_MIN = -32768
MORPH_DELTA_MAX = 32767
# u4 offset + u4 count, per group.
MORPH_GROUP_ENTRY_SIZE = 8
# id (u2) + 3 * s2 delta.
MORPH_VERTEX_SIZE = 8
# A bone pairing the symmetry table has nothing to mirror.
NO_MIRROR_BONE = -1
# How closely two corners' normals must agree to be the same entry - see
# _normal_clusters. One degree: measured across a character mesh, loops the
# importer gave an identical normal come back differing by at most 0.34
# degrees and usually 0.01, while a real shading split is a large angle.
NORMAL_MERGE_COSINE = math.cos(math.radians(1.0))

FTYPE_TRIANGLE_STRIP = 6

_MATERIAL_BYTE_FIELDS = (
    "unk_min_11", "unk_min_10", "unk_min_09", "unk_min_08", "unk_min_07",
    "unk_min_06", "unk_min_05", "unk_min_04", "unk_min_03", "unk_min_02",
    "unk_min_01", "material_flag", "diffuse_map", "intensity_specular_r",
    "intensity_specular_g", "intensity_specular_b", "unk_00", "unk_01",
    "specular_scale", "unk_02",
)
_MATERIAL_NO_TEXTURE_FIELDS = (
    "bump_map", "opacity_map", "generic_specular_map", "custom_specular_map",
)

# Which shader-group input each of the material's texture slots is wired to
# on import (see engines/cie/material.py). Read back the same way on export,
# so a texture swapped in Blender is the one that gets written.
_TEXTURE_SLOT_INPUTS = (
    ("diffuse_map", "Diffuse BM"),
    ("bump_map", "Normal NM"),
    ("opacity_map", "Alpha BM"),
    ("custom_specular_map", "Special Specular MM"),
)

# face_index primitive types (RE4UHD BIN format, same as DirectX D3DPT_* values)
FCOUNT_TYPES = {
    5: "FTYPE_TRIANGLE_LIST",  # fcount/3 triangles, 3 sequential verts per triangle
    6: "FTYPE_TRIANGLE_STRIP",  # fcount-2 triangles, alternating winding
    7: "FTYPE_TRIANGLE_FAN",  # fcount-2 triangles, fan around first vertex
    8: "FTYPE_QUAD_LIST",  # fcount/4 quads, each split into 2 triangles
}


def _validate_bin_mesh(bin_bytes, bl_object_name):
    """Refuse a .bin that is not a model.

    Camera, lighting and collision data share the extension and are listed
    identically, so this is what a user selecting the wrong entry hits. The
    header has to be there to read, and then the flags word says outright
    whether this is a mesh - a size check alone lets an imposter through to
    parse garbage offsets and die on an EOFError instead.
    """
    re4uhd_bin_mesh_hdr_size = 80
    if len(bin_bytes) < re4uhd_bin_mesh_hdr_size:
        raise AlbamCheckFailure(
            f"The {bl_object_name}' is not a valid mesh BIN file and probably contains a non-geometry data",
            details=f"The file is smaller than a minimum size {re4uhd_bin_mesh_hdr_size} bytes",
            solution="Select another .BIN file"
        )
    flags = struct.unpack_from("<I", bin_bytes, BIN_FLAGS_OFFSET)[0]
    if not flags & BIN_FLAG_IS_MESH:
        raise AlbamCheckFailure(
            f"The {bl_object_name}' is not a valid mesh BIN file and probably contains a non-geometry data",
            details=f"Its flags are {flags:#010x}, without the {BIN_FLAG_IS_MESH:#010x} bit every "
                    f"mesh carries - this is camera, lighting or collision data",
            solution="Select another .BIN file"
        )


@blender_registry.register_import_function(app_id="re4uhd", extension="bin", albam_asset_type="MODEL")
def build_blender_model(vfile: VirtualFile, context: bpy.types.Context) -> bpy.types.Object:
    bin_bytes = vfile.get_bytes()
    bl_object_name = vfile.display_name

    _validate_bin_mesh(bin_bytes, bl_object_name)

    bin = Re4UhdBin.from_bytes(bin_bytes)
    bin._read()
    locations = [_yz_flip(v.x, v.y, v.z) for v in bin.vertex_positions]
    faces, mat_face_ranges = _build_faces(bin)

    bl_mesh = bpy.data.meshes.new(bl_object_name)
    bl_mesh.from_pydata(locations, [], faces)
    bl_mesh.update()

    if bin.texcoords:
        uv_layer = bl_mesh.uv_layers.new(name="uv")
        for loop in bl_mesh.loops:
            uv = bin.texcoords[loop.vertex_index]
            uv_layer.data[loop.index].uv = (uv.u, 1.0 - uv.v)  # flip V for Blender

    if bin.normals:
        loop_normals = []
        for loop in bl_mesh.loops:
            n = bin.normals[loop.vertex_index]
            loop_normals.append(_decode_normal(n))
        bl_mesh.normals_split_custom_set(loop_normals)

    if bin.header.flags & BIN_FLAG_VERTEX_COLORS and bin.vertex_colors:
        _build_vertex_colors(bl_mesh, bin.vertex_colors)

    mesh_properties = bl_mesh.albam_custom_properties.get_custom_properties_for_appid("re4uhd")
    mesh_properties.set_from_source(bin.header)
    tpl_vfile = _resolve_tpl(vfile, bin, context)
    mesh_properties.tpl_id = tpl_vfile.display_name if tpl_vfile else ""
    _apply_materials(bl_mesh, bin, mat_face_ranges, tpl_vfile)
    bl_mesh_ob = bpy.data.objects.new(f"{bl_object_name}.000", bl_mesh)
    _build_shape_keys(bl_mesh_ob, bin)

    # usually only one armature is full, other bin files include only bones used by the mesh
    # `context`, not bpy.context: scenario.py substitutes one carrying its own
    # options so an embedded room model never binds to whatever armature the
    # user happens to have selected in the BIN import panel.
    shared_armature = context.scene.albam.import_options_bin.shared_armature
    root_vfile = vfile.root_vfile
    skeleton, skeleton_is_new = _build_armature(
        bl_object_name, bin, context, shared_armature,
        archive_id=root_vfile.name if root_vfile else "")

    if skeleton:
        # The model's own bone table, entry for entry. An armature it shares
        # with the rest of its archive is not its skeleton, bones nothing is
        # weighted to are in nothing else here (see _bones_to_write), and an
        # id the table names twice has one bone between the two of them - so
        # this is the only place the table itself survives.
        bl_mesh_ob[BONE_IDS_PROPERTY] = [bone.bone_id for bone in bin.bones]
        bl_mesh_ob[BONE_PARENTS_PROPERTY] = [bone.parent for bone in bin.bones]
        if bin.symmetry_table:
            bl_mesh_ob[BONE_MIRROR_IDS_PROPERTY] = list(bin.symmetry_table.mirror_bone_ids)
        if bin.bone_pairs:
            bl_mesh_ob[BONE_PAIRS_PROPERTY] = [
                value
                for line in bin.bone_pairs.line
                for value in (line.helper_bone_id, line.bone_a_id, line.bone_b_id, line.percent)
            ]
        bl_mesh_ob[BONE_OFFSETS_PROPERTY] = [
            coordinate for bone in bin.bones for coordinate in (bone.x, bone.y, bone.z)]
        _apply_weights(bl_mesh_ob, bin)
        arm_mod = bl_mesh_ob.modifiers.new("Armature", 'ARMATURE')
        arm_mod.object = skeleton
        arm_mod.use_vertex_groups = True

    # Only the model that brought the armature in is represented by it. A
    # model reusing one gets an empty of its own, so each stays a separate
    # asset to export - otherwise every part of a character would be parented
    # to the same object and exporting any one of them would sweep up the
    # rest.
    if skeleton and skeleton_is_new:
        bl_object = skeleton
    else:
        bl_object = bpy.data.objects.new(bl_object_name, None)
        context.collection.objects.link(bl_object)

    # Linking is what puts an object in the scene: one that only exists in
    # bpy.data is invisible in the viewport and absent from renders, even
    # though it has geometry and shows up in bpy.data.objects. The armature
    # was already linked in _build_armature, so before this a character
    # imported as a skeleton with nothing on it.
    context.collection.objects.link(bl_mesh_ob)
    bl_mesh_ob.parent = bl_object
    return bl_object


@blender_registry.register_custom_properties_mesh("bin_cie_mesh", ("re4uhd",))
@blender_registry.register_blender_prop
class BinCIEMeshCustomProperties(bpy.types.PropertyGroup):
    """Header values a Blender mesh has nowhere else to keep.

    Everything else in the header is either geometry Blender holds directly
    or an offset the exporter computes, so only these survive a round trip by
    being stored here rather than read back off the file being replaced.
    """
    # The exponent of the divisor morph deltas are stored against:
    # delta / 2 ** vertex_scale.
    vertex_scale: bpy.props.IntProperty(name="Vertex Scale", default=0, options=set())  # noqa: F821
    # How many TPL slots the materials address. The count is what pairs a
    # model with the right .tpl in its archive.
    num_tpl: bpy.props.IntProperty(name="TPL Slots", default=0, options=set())  # noqa: F821
    # The .tpl import resolved for the model (see choose_tpl) - the one a
    # texture added in Blender becomes a new slot of. Not in the header.
    tpl_id: bpy.props.StringProperty(name="TPL", default="", options=set())  # noqa: F821

    def set_from_source(self, bin_header):
        self.vertex_scale = bin_header.vertex_scale
        self.num_tpl = bin_header.num_tpl


def _yz_flip(x, y, z):
    """Convert Y-up (RE4, milimeters) to Z-up (Blender, meters)."""
    return (x * GLOBAL_SCALE, -z * GLOBAL_SCALE, y * GLOBAL_SCALE,)


def _zy_flip(x, y, z):
    """Convert Z-up (Blender, meters) to Y-up (RE4, millimeters).

    The exact inverse of _yz_flip: that maps (X, Y, Z) to (X, -Z, Y), so
    coming back means (x, z, -y), not (x, y, -z).
    """
    return (x / GLOBAL_SCALE, z / GLOBAL_SCALE, -y / GLOBAL_SCALE)


def _build_shape_keys(bl_ob, bin):
    """Morph targets as shape keys.

    A delta goes through the same axis change as the position it is added to
    - _yz_flip, negation included - or the morph moves the wrong way in
    depth while the base mesh sits correctly. It is additionally divided by
    2 ** vertex_scale, the exponent the header stores for exactly this.
    """
    if not bin.morphs:
        return
    extra_scale = 2 ** bin.header.vertex_scale

    bl_ob.shape_key_add(name="Basis", from_mix=False)
    for group_index, mgroup in enumerate(bin.morphs.morph_groups):
        shape_key = bl_ob.shape_key_add(name=str(group_index).zfill(3), from_mix=False)
        for vtx in mgroup.body.vertices:
            delta = _yz_flip(vtx.position.x, vtx.position.y, vtx.position.z)
            shape_key.data[vtx.id].co.x += delta[0] / extra_scale
            shape_key.data[vtx.id].co.y += delta[1] / extra_scale
            shape_key.data[vtx.id].co.z += delta[2] / extra_scale


def _decode_normal(n):
    normal_fix = math.sqrt(n.x ** 2 + n.y ** 2 + n.z ** 2)
    if normal_fix == 0:
        normal_fix = 1
    return (n.x / normal_fix, n.z / normal_fix * -1, n.y / normal_fix)


def _encode_normal(vector, n, extended=True):
    NORMAL_FIX = GLOBAL_NORMAL_FIX_EXTENDED if extended else GLOBAL_NORMAL_FIX_REDUCED
    vector.x = n.x * NORMAL_FIX
    vector.y = n.z * NORMAL_FIX
    vector.z = - n.y * NORMAL_FIX


def _build_faces(bin):
    # RE4UHD uses a non-indexed mesh layout: vertex_positions has one entry
    # per face-corner (no vertex sharing). Faces are formed by consuming vertices
    # sequentially, grouped per material and per strip within each material.
    faces = []
    mat_face_ranges = []
    vertex_offset = 0

    for mat_i, material in enumerate(bin.materials):
        fi = material.face_index
        mat_start = len(faces)

        for strip in fi.strips:
            verts = list(range(vertex_offset, vertex_offset + strip.fcount))
            vertex_offset += strip.fcount
            _process_strip(faces, verts, strip.ftype)

        mat_face_ranges.append((mat_start, len(faces)))

    return faces, mat_face_ranges


def _process_strip(faces, verts, ftype):
    """Append triangles from a single strip to the faces list."""
    ftype_str = FCOUNT_TYPES.get(ftype, "")
    match ftype_str:
        case "FTYPE_TRIANGLE_LIST":
            # Each consecutive triplet = one triangle
            for tri in chunks(verts, 3):
                if len(tri) == 3 and tri[0] != tri[1] and tri[0] != tri[2] and tri[1] != tri[2]:
                    faces.append(tuple(tri))
        case "FTYPE_TRIANGLE_STRIP":
            # Triangle strip with alternating winding
            if len(verts) < 3:
                return
            bkface = -1
            p1, p2, p3 = verts[0], verts[1], verts[2]
            bkface = -bkface  # -> 1
            if p1 != p2 and p1 != p3 and p2 != p3:
                faces.append((p1, p2, p3))
            for i in range(1, len(verts) - 2):
                bkface = -bkface
                p1, p2, p3 = p2, p3, verts[i + 2]
                if p1 != p2 and p1 != p3 and p2 != p3:
                    if bkface == 1:
                        faces.append((p1, p2, p3))
                    else:
                        faces.append((p3, p2, p1))

        case "FTYPE_TRIANGLE_FAN":
            # Fan around the first vertex
            center = verts[0]
            for i in range(2, len(verts)):
                p1, p2, p3 = center, verts[i - 1], verts[i]
                if p1 != p2 and p1 != p3 and p2 != p3:
                    faces.append((p1, p2, p3))
        case "FTYPE_QUAD_LIST":
            # Each group of 4 verts = 1 quad = 2 triangles
            for quad in chunks(verts, 4):
                if len(quad) == 4:
                    p1, p2, p3, p4 = quad
                    if p1 != p2 and p1 != p3 and p2 != p3:
                        faces.append((p1, p2, p3))
                    if p1 != p3 and p1 != p4 and p3 != p4:
                        faces.append((p1, p3, p4))
        case _:
            print(f"[re4uhd] WARNING: unknown ftype={ftype}, {len(verts)} verts skipped")


def _apply_materials(bl_mesh, bin, mat_face_ranges, tpl_vfile):
    build_blender_materials(bl_mesh, bin, tpl_vfile)
    for mat_i, (start, end) in enumerate(mat_face_ranges):
        for fi in range(start, end):
            bl_mesh.polygons[fi].material_index = mat_i


ARCHIVE_PROPERTY = "cie.source_archive"
# The bone ids the model was imported with, one per table entry and in the
# order the table had them (see build_blender_model).
#
# A table may name the same id twice, and the armature cannot say so: a bone
# is addressed by id everywhere it matters - the weights, the vertex groups
# named after them, animation retargeting - so the scene has exactly one bone
# per id and a second one would only be a bone named "5.001" that nothing
# means. The repeats live here instead, and this list is what export writes
# the table back from. The table is written in bone id order, which puts two
# entries sharing an id next to each other, so their order here is the order
# they are written in.
BONE_IDS_PROPERTY = "cie.bone_ids"
# The parent each of those entries had in this model's own table. A shared
# armature cannot hold them: measured over one character archive, 10 of its
# 119 bone ids are given different parents by different models, and some
# models root a bone whose parent is present. Whatever the game reads them
# for, they are the model's own and are carried rather than recomputed.
BONE_PARENTS_PROPERTY = "cie.bone_parents"
# The DBL_JNT ("double joint") table, flattened: four ints per line -
# (helper bone id, bone a id, bone b id, blend percent) - see the .ksy
# comment on pair_line. Bone ids rather than a Blender-side structure
# because the block outlives an edited bone table only by naming ids, the
# same reasoning BONE_IDS_PROPERTY follows.
BONE_PAIRS_PROPERTY = "cie.bone_pairs"
# The pXFlip / symmetry table, aligned with BONE_IDS_PROPERTY: mirror_ids[i]
# is the bone bin.bones[i] mirrors to, or NO_MIRROR_BONE. See the .ksy
# comment on the symmetry type.
BONE_MIRROR_IDS_PROPERTY = "cie.bone_mirror_ids"
# The parent-relative offset each of those entries had, flattened to x, y, z
# per entry - the raw values the file stores, not Blender's.
#
# Only a repeat reads them back. Every id the armature does have a bone for
# is written from that bone, so moving it in Blender is an edit the export
# sees; a repeat has no bone of its own to move, and writing back exactly
# what it came with is the only answer that does not invent one.
BONE_OFFSETS_PROPERTY = "cie.bone_offsets"


def _find_reusable_armature(bin, context, archive_id):
    """An armature already imported from `archive_id` that covers every bone
    this model uses, or None.

    A character archive holds one model carrying the whole skeleton and many
    carrying only the bones they need - a head, a hand, a level-of-detail
    copy. Importing them one after another otherwise leaves a scene full of
    part-skeletons that don't move together; reusing the fullest one binds
    every part to the same rig.

    Scoped to the archive it came from because bone ids are per-model
    integers, not names: every character in the game numbers its bones from
    0, so two characters in one scene would look like each other's skeletons.
    """
    needed = {str(bone.bone_id) for bone in bin.bones}
    best = None
    for bl_object in context.scene.objects:
        if bl_object.type != "ARMATURE":
            continue
        if bl_object.get(ARCHIVE_PROPERTY) != archive_id:
            continue
        names = {bone.name for bone in bl_object.data.bones}
        if needed <= names and (best is None or len(names) > len(best.data.bones)):
            best = bl_object
    return best


def _build_armature(bl_object_name, bin, context, shared_armature=None, archive_id=None):
    """Create an armature object from BIN bones and return it, or None if no bones."""
    if not bin.bones:
        return None, False

    existing = shared_armature
    if existing is None and archive_id:
        existing = _find_reusable_armature(bin, context, archive_id)
    if existing:
        print(f"[re4uhd] armature: reusing '{existing.name}' ({len(bin.bones)} bones)")
        return existing, False

    # One bone per id, not one per table entry: see BONE_IDS_PROPERTY for
    # why a repeated id has nowhere in the armature to go. The first entry
    # is the one the bone stands for, and the repeats are carried on the mesh.
    own_bones = []
    seen_ids = set()
    for bone in bin.bones:
        if bone.bone_id not in seen_ids:
            seen_ids.add(bone.bone_id)
            own_bones.append(bone)

    bone_data = {b.bone_id: b for b in own_bones}

    def world_pos(bone_id, visited=None):
        """Recursively accumulate local offsets (same unit as vertices) to world position."""
        if visited is None:
            visited = set()
        if bone_id in visited:
            return Vector((0.0, 0.0, 0.0))
        visited.add(bone_id)
        b = bone_data[bone_id]
        # Y-up (RE4) -> Z-up (Blender), game units -> Blender meters
        local = Vector((b.x * GLOBAL_SCALE, -b.z * GLOBAL_SCALE, b.y * GLOBAL_SCALE))
        if b.parent == b.bone_id or b.parent not in bone_data:
            return local
        return world_pos(b.parent, visited) + local

    world_positions = {b.bone_id: world_pos(b.bone_id) for b in own_bones}

    arm_data = bpy.data.armatures.new(f"{bl_object_name}_armature")
    arm_ob = bpy.data.objects.new(f"{bl_object_name}_armature", arm_data)
    arm_ob[ARCHIVE_PROPERTY] = archive_id or ""
    context.collection.objects.link(arm_ob)

    # Use bpy.ops with a reliable override to enter edit mode
    prev_active = context.view_layer.objects.active

    context.view_layer.objects.active = arm_ob
    bpy.ops.object.mode_set(mode='EDIT')

    edit_bone_map = {}
    # Create bones
    for bone in own_bones:
        blender_bone = arm_data.edit_bones.new(f"{bone.bone_id}")
        blender_bone['cie.anim_retarget'] = str(bone.bone_id)
        head = world_positions[bone.bone_id]
        blender_bone.head = head
        children = [c for c in own_bones
                    if c.parent == bone.bone_id and c.bone_id != bone.bone_id]
        if children:
            child_avg = sum((world_positions[c.bone_id] for c in children), Vector((0, 0, 0)))
            child_avg /= len(children)
            blender_bone.tail = (child_avg if (child_avg - head).length > 0.001
                                 else head + Vector((0, 0, 0.02)))
        else:
            blender_bone.tail = head + Vector((0, 0, 0.02))

        edit_bone_map[bone.bone_id] = blender_bone

    for bone in own_bones:
        if bone.parent != bone.bone_id and bone.parent in edit_bone_map:
            edit_bone_map[bone.bone_id].parent = edit_bone_map[bone.parent]
            edit_bone_map[bone.bone_id].use_connect = False

    bpy.ops.object.mode_set(mode='OBJECT')
    context.view_layer.objects.active = prev_active

    # Show bones in front of the mesh (same style as MT Framework armatures in albam)
    arm_ob.show_in_front = True
    arm_data.display_type = 'STICK'
    return arm_ob, True


def _apply_weights(mesh_ob, bin):
    """
    Create vertex groups and assign bone weights.

    bin.indexes[i]  = value is the index j for weights table bin.weights[j]
    bin.weights[j]  = WeightMap entry: up to 3 (bone_id, weight/255) pairs;
                      count tells how many bones are active (1-3).
    """
    if not bin.weights or not bin.indexes:
        return

    weight_index = list(bin.indexes)
    weight_maps = list(bin.weights)
    vg_cache = {}  # bone_id -> VertexGroup

    def get_vg(bone_id):
        name = f"{bone_id}"
        if name not in vg_cache:
            vg_cache[name] = mesh_ob.vertex_groups.new(name=name)
        return vg_cache[name]

    for vert_i, wm_idx in enumerate(weight_index):
        if wm_idx >= len(weight_maps):
            continue
        wm = weight_maps[wm_idx]

        # Collect active bone weights and normalize so they sum to 1.0.
        # Weights are stored as raw bytes (0-255) whose sum may not equal 255.
        # Dividing by actual sum ensures full vertex coverage.
        active = []
        for i in range(wm.count):
            active.append((wm.bone_ids[i], wm.weights[i]))

        total = sum(w for _, w in active)
        if total == 0:
            continue

        for bone_id, raw_w in active:
            get_vg(bone_id).add([vert_i], raw_w / total, 'REPLACE')

    print(f"[re4uhd] weights: {len(weight_index)} verts, {len(vg_cache)} vertex groups")


AUTO_TPL = "__auto__"


def _tpl_entry_count(vfile):
    """How many texture slots a .tpl has, or None if it won't parse."""
    from .structs.tpl import Tpl
    try:
        tpl = Tpl.from_bytes(vfile.get_bytes())
        tpl._read()
        return tpl.num_tpl
    except Exception:
        return None


def _entry_number(display_name):
    """The archive entry number a file was unpacked under, or None.

    Entries in these containers have no names of their own, only a position,
    so albam numbers them "<archive>_NNN.<ext>" (see engines/cie/fs.py). That
    number is the only thing relating one entry to another.
    """
    stem = display_name.rsplit(".", 1)[0]
    _, _, number = stem.rpartition("_")
    return int(number) if number.isdigit() else None


def _tpl_candidates(vfs, bin_vfile):
    """The .tpl files a model could be addressing.

    Its own archive first, since that is where a model's textures live. A
    model whose root holds none falls back to every .tpl in the VFS - which
    is what a model re-imported after export is: it comes from an export
    root, which has no textures of its own, and re-importing to check an
    edit should still show it textured.
    """
    root_id = bin_vfile.tree_node.root_id
    candidates = [vf for vf in vfs.file_list
                  if vf.tree_node.root_id == root_id and
                  vf.display_name.lower().endswith(".tpl")]
    if candidates:
        return candidates
    return [vf for vf in vfs.file_list if vf.display_name.lower().endswith(".tpl")]


def choose_tpl(vfs, bin_vfile, bin):
    """The .tpl a model's materials address, or None if its archive has none.

    A model does not name its .tpl. Its materials hold indices into one, and
    the archive holds many - a character archive can carry 75 of them for 120
    models - so the pairing has to be worked out.

    Three things decide it, in order:

    1. The .tpl must have enough slots for every texture index the materials
       reference. A .tpl with fewer cannot be the one, whatever else fits.
    2. Its slot count should equal the model's own num_tpl, which counts the
       slots the model addresses.
    3. Failing a tie-break on those, the nearest .tpl following the model in
       the archive wins, then the nearest before it - packing writes a model
       and then its textures.

    Measured over every mesh model in a set of character archives (2566 of
    them): this picks a .tpl with enough slots for 99.9%, and one whose count
    matches exactly for 98.1%. Taking the archive's first .tpl, which is what
    the import panel used to default to, is right for 52%.
    """
    candidates = _tpl_candidates(vfs, bin_vfile)
    if not candidates:
        return None

    needed = 0
    for material in bin.materials:
        for slot in (material.diffuse_map, material.bump_map,
                     material.opacity_map, material.custom_specular_map):
            if slot != NO_TEXTURE:
                needed = max(needed, slot + 1)
    declared = bin.header.num_tpl
    bin_number = _entry_number(bin_vfile.display_name)

    def rank(vfile):
        count = _tpl_entry_count(vfile)
        number = _entry_number(vfile.display_name)
        known = number is not None and bin_number is not None
        distance = abs(number - bin_number) if known else 1 << 16
        follows = known and number > bin_number
        return (
            0 if (count is not None and count >= needed) else 1,
            0 if count == declared else 1,
            0 if follows else 1,
            distance,
        )

    return min(candidates, key=rank)


def _resolve_tpl(vfile, bin, context):
    """The .tpl vfile to build this model's materials from.

    "Auto" is the default because a model's .tpl is not something a user can
    reasonably be expected to know: the entries have no names, only numbers.
    An explicit choice is honoured as long as it is still in the same
    archive.
    """
    vfs = context.scene.albam.vfs
    selected = context.scene.albam.import_options_bin.tpl_file_id
    if selected and selected != AUTO_TPL:
        # Looked up across the whole VFS, not just this model's own archive:
        # an explicit choice is the user's, and a model re-imported from an
        # export root has no archive of its own to find a .tpl in.
        chosen = next((vf for vf in vfs.file_list if vf.name == selected), None)
        if chosen is not None:
            return chosen
    known = _catalog_tpl(vfs, vfile)
    if known is not None:
        return known
    named = _same_name_tpl(vfs, vfile)
    if named is not None:
        return named
    return choose_tpl(vfs, vfile, bin)


def _same_name_tpl(vfs, vfile):
    """For a cutscene part (an .evd entry such as event/model/ev0100/ev0101.bin)
    the .tpl of the same name next to it - what the scene's set_parts packet
    pairs it with. Entries of an .evd carry no number, so choose_tpl's
    "nearest .tpl" rule cannot tell them apart: Ashley's face got the
    scene's slots 2-4 instead of her own 21-23."""
    path = (getattr(vfile, "relative_path", "") or "").replace("\\", "/").lstrip("/")
    if "/" not in path or not path.lower().endswith(".bin") or not hasattr(vfile, "tree_node"):
        return None   # a room's embedded model (scenario.py) has no path of its own
    wanted = path[:-4] + ".tpl"
    root_id = vfile.tree_node.root_id
    return next((vf for vf in vfs.file_list if vf.tree_node.root_id == root_id and
                 (vf.relative_path or "").replace("\\", "/").lstrip("/") == wanted), None)


def _catalog_tpl(vfs, vfile):
    """The .tpl the character catalog says this model uses, or None.

    Where a model's slot count fits several .tpl files of its archive, the
    layout heuristic in choose_tpl can pick the wrong one: Leon's hand poses
    (pl00_014..021) sit right after the 2-slot .tpl they use, and the rule
    "prefer the .tpl that follows" picked the radio's, far away - the hands
    imported wearing a phone keypad. The catalog records those cases.
    """
    from .chararc import bio4_relative, catalog_lookup, load_catalog
    root = vfile.root_vfile
    _bio4, rel = bio4_relative(root.absolute_path if root else "")
    if not rel:
        return None
    try:
        # A cutscene holds several characters: any of theirs may name this part.
        overrides = {}
        for char_id in load_catalog().get("characters", {}):
            _char, target = catalog_lookup(rel, char_id=char_id)
            overrides.update((target or {}).get("tpl_overrides") or {})
    except (OSError, ValueError):
        return None
    wanted = overrides.get(vfile.display_name)
    if not wanted:
        return None
    root_id = vfile.tree_node.root_id
    return next((vf for vf in vfs.file_list
                 if vf.tree_node.root_id == root_id and vf.display_name == wanted), None)


def _get_tpl_files_enum(self, context):
    """The .tpl choices for the selected model, "Auto" first."""
    items = [(AUTO_TPL, "Auto", "Pick the .tpl this model's own materials fit")]
    vfs = context.scene.albam.vfs
    try:
        item = vfs.file_list[vfs.file_list_selected_index]
        root_id = item.tree_node.root_id
    except (IndexError, AttributeError, RuntimeError):
        return items

    for vf in vfs.file_list:
        if vf.display_name.lower().endswith('.tpl') and vf.tree_node.root_id == root_id:
            items.append((vf.name, vf.display_name, ""))
    return items


def filter_armatures(self, obj):
    # TODO: filter by custom properties that indicate is
    # a RE5 compatible armature
    return obj.type == 'ARMATURE'


@blender_registry.register_blender_prop_albam(name='import_options_bin')
class ImportOptionsBIN(bpy.types.PropertyGroup):
    tpl_file_id: bpy.props.EnumProperty(
        items=_get_tpl_files_enum,
        description="Which .tpl the model's textures come from. Auto works it "
                    "out from the model's own materials",
    )
    # An override. Left empty, import reuses an armature already brought in
    # from the same archive that covers this model's bones - see
    # _find_reusable_armature.
    shared_armature: bpy.props.PointerProperty(
        name="Armature", type=bpy.types.Object, poll=filter_armatures)  # noqa: F821

    def get_tpl_file(self, context):
        """Get the selected .tpl VirtualFile object"""
        vfs = context.scene.albam.vfs
        try:
            return vfs.file_list[self.tpl_file_id]
        except (KeyError, RuntimeError):
            return None


@blender_registry.register_import_options_custom_draw_func(extension='bin')
def draw_bin_options(panel_instance, context):
    panel_instance.bl_label = "BIN Options"
    layout = panel_instance.layout
    options = context.scene.albam.import_options_bin
    layout.label(text="Textures")
    layout.prop(options, 'tpl_file_id', text="")
    layout.label(text="Attach to armature (optional)")
    layout.prop(options, 'shared_armature', text="")


@blender_registry.register_import_options_custom_poll_func(extension='bin')
def poll_bin_options(panel_instance, context):
    return True


@blender_registry.register_import_operator_poll_func(extension='bin')
def poll_import_operator_for_bin(panel_class, context):
    # Import is always available: with "Auto" there is nothing for the user
    # to choose first, and a model whose archive has no .tpl at all still
    # imports, just without textures.
    return True


def _align(size, alignment=16):
    """`size` rounded up to `alignment`."""
    return (size + alignment - 1) // alignment * alignment


def _classify_mesh_ob(bl_mesh_ob):
    """
    As RE4UHD .bin files can have full or partial armature, we need to classify the mesh
    object to determine how to handle it.
    """
    if bl_mesh_ob:
        parent = bl_mesh_ob.parent
        armature_mod = bl_mesh_ob.modifiers.get("Armature")
        armature = armature_mod.object if armature_mod else None
        bin_type = None
        if parent and parent.type == 'ARMATURE':
            bin_type = 'full armature'
        elif parent and parent.type == 'EMPTY' and armature_mod:
            bin_type = 'inherited armature'
        else:
            bin_type = 'static'  # not sure if it exist
        return bin_type, armature


def _claimed_id(bone_name, repeated_ids=()):
    """The .bin bone id a Blender bone name claims outright, or None.

    Import names each bone after its id (see _build_armature), so the name is
    the id coming back. A zero-padded spelling names the same id its
    canonical form does, so "05" and "5" claim one id between them rather
    than one each.

    Blender's own ".001" suffix is stripped for an id in `repeated_ids`, the
    ones the model's own table named more than once. Import used to make a
    bone per table entry, so a scene saved before repeated ids were carried
    on the mesh has a second bone named "5.001" for one named "5". Any other
    suffixed bone is one the user made, duplicating "12" into "12.001" say,
    and stays a bone of its own.
    """
    stripped = BLENDER_NAME_SUFFIX.sub("", bone_name)
    if stripped != bone_name and stripped.isdigit() and int(stripped) in repeated_ids:
        bone_name = stripped
    if bone_name.isdigit() and int(bone_name) < 255:
        return int(bone_name)
    return None


def _is_repeat_alias(bone_name, repeated_ids):
    """Whether `bone_name` is a ".001" copy of a repeated id (see
    _claimed_id), which shares that id rather than colliding with it."""
    return (BLENDER_NAME_SUFFIX.search(bone_name) is not None and
            _claimed_id(bone_name, repeated_ids) is not None)


def _bone_ids_by_name(all_bones, repeated_ids=()):
    """{bone name: id}, with no two bones landing on the same id - bar a
    ".001" copy of an id in `repeated_ids`, which shares it (see _claimed_id).

    A bone named after an id claims it (see _claimed_id); a bone the user
    added by hand falls back to its position in the armature, which at least
    stays inside the u1 the format allows. That position can be the very
    number an id-named bone elsewhere claims - a hand-added bone at index 5
    collides with one named "5" wherever it sits. Claimed ids are therefore
    reserved up front, and anything colliding with one takes the nearest free
    id the format allows instead of silently doubling up - a model bound to
    the upper half of a shared rig leaves the ids below it free, so the
    search wraps rather than stopping at 254.

    An armature can hold more bones than the format can name, since only some
    of them are ever written (see _bones_to_write) - a rig carrying control
    and IK bones nothing is weighted to, say. A bone left with no free id is
    simply absent from the mapping; whether that matters is decided where the
    table is written, not here.

    When "5" and a padded "05" both claim id 5, the canonical spelling gets it
    whatever their order, since that is the name import gives the bone.
    """
    used = {claimed for claimed in (_claimed_id(bone.name, repeated_ids) for bone in all_bones)
            if claimed is not None}
    taken = set()
    ids = {}
    canonical_first = sorted(
        enumerate(all_bones),
        key=lambda item: item[1].name != str(_claimed_id(item[1].name, repeated_ids)))
    for i, bone in canonical_first:
        bone_id = _claimed_id(bone.name, repeated_ids)
        if bone_id is not None and _is_repeat_alias(bone.name, repeated_ids):
            ids[bone.name] = bone_id
            taken.add(bone_id)
            continue
        if bone_id is None or bone_id in taken:
            preferred = min(i, 254)
            search = list(range(preferred, 255)) + list(range(preferred))
            bone_id = next((c for c in search if c not in used and c not in taken), None)
            if bone_id is None:
                continue
        taken.add(bone_id)
        ids[bone.name] = bone_id
    return ids


def _bones_to_write(bl_armature, ids, used_ids, own_ids=()):
    """The armature's bones this model needs: the ones it was imported with,
    the ones its weights name, and the ones between those.

    An armature in the scene is not one model's skeleton. Import binds a
    model to an armature already brought in from the same archive whenever
    that one covers its bones (see _find_reusable_armature), so a character's
    parts share one rig - and writing all of it back gave a model that used
    two bones the whole character's table instead.

    `own_ids` is what the model was imported with, so an unedited one writes
    back the table it came with, bones nothing is weighted to included. On
    top of that go the bones the weights name, which is what covers a model
    weighted to a bone it did not have before, or built in Blender with no
    imported table behind it at all.

    A bone names its parent by id, so a bone kept without the bones under
    which it hangs could not say where it is. Every bone on the path from a
    weighted bone up to the deepest bone all of them share is therefore kept
    too, and that last one is written as a root - exactly as a partial table
    in a shipped model is, theirs starting at whatever bone the part hangs
    from rather than at the skeleton's own root. Measured over a verified
    dataset, taking the shared bone as the root keeps the table inside the
    one the model came with, and walking all the way to the skeleton's root
    does not.
    """
    all_bones = list(bl_armature.data.bones)
    by_id = {}
    for bone in all_bones:
        if bone.name in ids:
            by_id.setdefault(ids[bone.name], bone)

    kept = set()
    for bone_id in own_ids:
        bone = by_id.get(bone_id)
        if bone is not None:
            kept.add(bone.name)

    # Each used bone's line of descent, root first.
    chains = []
    for bone_id in sorted(used_ids):
        bone = by_id.get(bone_id)
        if bone is not None:
            chains.append(list(reversed(bone.parent_recursive)) + [bone])

    by_root = {}
    for chain in chains:
        by_root.setdefault(chain[0].name, []).append(chain)
    for sharing_a_root in by_root.values():
        shared = 0
        for depth in range(min(len(chain) for chain in sharing_a_root)):
            if len({chain[depth].name for chain in sharing_a_root}) > 1:
                break
            shared = depth
        for chain in sharing_a_root:
            kept.update(bone.name for bone in chain[shared:])

    # In the armature's own order, so the table is the same whichever order
    # the weights happened to name their bones in. One bone per id: a scene
    # saved before repeated ids were carried on the mesh has a "5.001"
    # standing for the same id as its "5", and the repeats are written from
    # what the model recorded, not from how many bones are named after an id.
    written = []
    seen = set()
    for bone in all_bones:
        if bone.name in kept and ids[bone.name] not in seen:
            seen.add(ids[bone.name])
            written.append(bone)
    return written


def _serialize_bones(dst_bin, bl_armature, used_ids=(), own_entries=None):
    """The bone table, as local offsets from each bone's parent.

    Holds the bones this model itself uses, not every bone of the armature it
    is bound to - see _bones_to_write.

    Written in non-decreasing bone-id order, which every shipped model is
    laid out in. Blender's own bone order is not id order, and a table in any
    other order does not read back as the same skeleton.

    Ids repeat in some shipped tables, and the armature has one bone per id,
    so a bone is expanded into one entry per time the model's own table named
    it - in the order it named them, which is what the sort puts them next to
    each other for. See _own_bone_table.

    The file stores a parent-relative offset per bone, while Blender holds
    absolute rest positions, so each one is differenced against its parent on
    the way out. Parent 0xFF means "no parent", and such a bone's offset is
    absolute - which is how the bone the table starts at is written when the
    model hangs off part of a larger skeleton.
    """
    own_entries = own_entries or {}
    all_bones = list(bl_armature.data.bones)
    repeated_ids = {bone_id for bone_id, entries in own_entries.items() if len(entries) > 1}
    ids = _bone_ids_by_name(all_bones, repeated_ids)
    bones = _bones_to_write(bl_armature, ids, used_ids, own_entries.keys())
    if not bones:
        # Nothing said which bones are used - a model with no weights at all.
        bones = all_bones
    unnamed = [bone.name for bone in bones if bone.name not in ids]
    if unnamed:
        raise AlbamCheckFailure(
            f"{bl_armature.name} needs to write more bones than the format can name",
            details=f"A bone is named by a single byte, so an exported table holds at "
                    f"most 255 of them, and {len(unnamed)} of the bones this model "
                    f"writes have no id left: {', '.join(unnamed[:5])}",
            solution="Remove bones the model does not need, or unweight the ones it "
                     "does not use",
        )
    kept = {bone.name for bone in bones}

    by_id = {}
    for bone in all_bones:
        if bone.name in ids:
            by_id.setdefault(ids[bone.name], bone)

    dst_bones = []
    for bone in sorted(bones, key=lambda b: ids[b.name]):
        bone_id = ids[bone.name]
        # A bone the model never listed still gets one entry: it is weighted
        # to now even if it was not before.
        entries = own_entries.get(bone_id) or [(None, None)]
        for occurrence, (recorded_parent, recorded_offset) in enumerate(entries):
            dst_bone = dst_bin.Bone(_parent=dst_bin, _root=dst_bin._root)
            dst_bone.bone_id = bone_id

            # The model's own parent for this entry if it recorded one, since
            # the armature it is bound to may be shared and disagree;
            # otherwise the armature's own hierarchy, clipped to the bones
            # being written.
            if (recorded_parent is not None and
                    (recorded_parent == NO_PARENT or recorded_parent in by_id)):
                dst_bone.parent = recorded_parent
                parent = None if recorded_parent == NO_PARENT else by_id[recorded_parent]
            else:
                parent = bone.parent if bone.parent and bone.parent.name in kept else None
                dst_bone.parent = ids[parent.name] if parent else NO_PARENT

            if occurrence and recorded_offset is not None:
                # A repeat has no bone of its own in the scene to read a
                # position off, so it goes back exactly as it came in - see
                # BONE_OFFSETS_PROPERTY.
                dst_bone.x, dst_bone.y, dst_bone.z = recorded_offset
            else:
                head = bone.head_local
                if parent:
                    head = head - parent.head_local
                dst_bone.x, dst_bone.y, dst_bone.z = _zy_flip(head.x, head.y, head.z)
            dst_bone.filler = 0
            dst_bone._check()
            dst_bones.append(dst_bone)
    return dst_bones


def _weight_key(bl_mesh_ob, vertex, group_ids):
    """(bone ids, weights) for one vertex, as the format stores them.

    Weights are percentages of 100, not fractions of 255, and at most three
    bones influence a vertex. The largest three win, and the remainder is
    folded into the biggest so they sum to 100 exactly - the game reads them
    as whole percent, so anything left over is simply lost influence.
    """
    influences = []
    for group in vertex.groups:
        bone_id = group_ids.get(group.group)
        if bone_id is None or group.weight <= 0:
            continue
        influences.append((group.weight, bone_id))
    if not influences:
        # A vertex in no vertex group still needs an entry: the format has no
        # way to say "unweighted", and a count of 0 is not something any
        # shipped model contains. Pinning it wholly to the first bone at
        # least keeps it attached to the model.
        return (0, 0, 0), (100, 0, 0), 1

    influences.sort(reverse=True)
    influences = influences[:MAX_BONE_INFLUENCES]
    total = sum(weight for weight, _ in influences)
    percents = [max(1, round(weight / total * 100)) for weight, _ in influences]
    percents[0] += 100 - sum(percents)
    if percents[0] < 1:
        # Three near-equal influences can push the first below 1 after the
        # others are floored up; give the largest share back to it.
        percents = [100 - (len(percents) - 1)] + [1] * (len(percents) - 1)

    bone_ids = [bone_id for _, bone_id in influences]
    while len(bone_ids) < 3:
        bone_ids.append(0)
        percents.append(0)
    return tuple(bone_ids), tuple(percents), len(influences)


def _collect_geometry(bl_mesh_objs, armature, matrix=None):
    """Everything per-corner the format needs, in the order it stores it.

    `armature` is the one the bone table is written from (see export_bin),
    which is what every mesh is baked relative to and what names its vertex
    groups' bones - a mesh parented under it without an Armature modifier of
    its own is part of the same model and has to land in the same space.

    The format is non-indexed: positions, normals, UVs and weight indices are
    all one entry per face corner, consumed sequentially by each material's
    strips, with no vertex sharing at all. That means no index buffer to
    build and no vertex welding to undo - a triangle is simply three more
    entries on the end of every array.

    Returns (groups, positions, normals, uvs, weight_indices, weight_table,
    source_vertices), where `groups` is one (bl_material, triangle count) per
    material in the order their corners appear, and `source_vertices` is one
    (bl_mesh_ob, vertex index) per corner - the Blender vertex a corner was
    built from, which is what a morph's per-corner deltas are keyed against
    (see _serialize_morphs).

    `matrix`, when given, is what every mesh is baked with instead: a room
    model is exported in its own space, which is neither where it is placed
    nor relative to any armature (see scenario.export_smd).
    """
    groups = []
    positions = []
    normals = []
    uvs = []
    weight_indices = []
    weight_table = []
    weight_lookup = {}
    source_vertices = []
    explicit_matrix = matrix

    all_bones = list(armature.data.bones) if armature else []
    # The same repeats _serialize_bones reads, so a weight and the bone table
    # agree on every id.
    repeated_ids = {bone_id for bone_id, entries in _own_bone_table(bl_mesh_objs).items()
                    if len(entries) > 1}
    bone_ids = _bone_ids_by_name(all_bones, repeated_ids)
    bone_names = {bone.name for bone in all_bones}

    for bl_mesh_ob in bl_mesh_objs:
        bl_mesh = bl_mesh_ob.data
        group_ids = {}
        if armature:
            for group in bl_mesh_ob.vertex_groups:
                if group.name in bone_ids:
                    group_ids[group.index] = bone_ids[group.name]
                elif group.name in bone_names:
                    raise AlbamCheckFailure(
                        f"{bl_mesh_ob.name} is weighted to {group.name!r}, a bone the "
                        f"format cannot name",
                        details="A bone is named by a single byte, so an armature can "
                                "only hand out 255 ids, and this one has more bones "
                                "than that. Weights on a bone left without an id would "
                                "otherwise fall onto the first bone instead.",
                        solution="Remove bones the model does not need, so every bone "
                                 "it is weighted to can be named",
                    )
                elif group.name.isdigit():
                    group_ids[group.index] = int(group.name)

        uv_layer = bl_mesh.uv_layers.active
        slots = bl_mesh_ob.material_slots

        # Object-level transforms are baked in: moving, rotating or scaling
        # the mesh itself is an edit like any other, and import leaves
        # everything at the origin so this is the identity for an unmodified
        # model. Normals go through the inverse transpose, which is what
        # keeps them perpendicular under a non-uniform scale.
        #
        # Relative to the armature, not the mesh's own matrix_world outright:
        # the file has no field for where the armature sits in the scene -
        # that is scenario placement, a separate concern from the model
        # itself (see scenario._place) - so bones are already written in the
        # armature's own local rest space, unaffected by it. A mesh normally
        # parented to its armature with an identity local transform inherits
        # the armature's matrix_world, so baking that in outright moved,
        # rotated or scaled the exported vertices by whatever the armature
        # object's own placement in the scene happened to be, while the bones
        # they are meant to bind to stayed exactly where they started -
        # skinning a moved mesh to an unmoved skeleton.
        matrix = explicit_matrix if explicit_matrix is not None else bl_mesh_ob.matrix_world
        if armature and explicit_matrix is None:
            matrix = armature.matrix_world.inverted_safe() @ matrix
        normal_matrix = matrix.to_3x3().inverted_safe().transposed()

        # Weights depend only on the vertex, while corners are visited once
        # per triangle they belong to.
        weight_keys = {}
        normal_clusters = _normal_clusters(bl_mesh)

        # Polygons grouped by material slot, so each material's corners are
        # contiguous - the strips can only address them that way.
        by_material = {}
        for polygon in bl_mesh.polygons:
            by_material.setdefault(polygon.material_index, []).append(polygon)

        for material_index in sorted(by_material):
            bl_material = (slots[material_index].material
                           if material_index < len(slots) else None)

            # What decides whether two triangles can share one entry in the
            # file - see _strips_from_triangles. Keyed on the vertex rather
            # than its position, since one vertex has one position, and on a
            # normal cluster rather than the normal itself (see
            # _normal_clusters).
            corners = {}
            corner_list = []
            triangles = []
            for polygon in by_material[material_index]:
                loops = list(polygon.loop_indices)
                # Fan-triangulate: an n-gon becomes n-2 triangles sharing its
                # first corner.
                for i in range(1, len(loops) - 1):
                    triangle = []
                    for loop_index in (loops[0], loops[i], loops[i + 1]):
                        loop = bl_mesh.loops[loop_index]
                        vertex = bl_mesh.vertices[loop.vertex_index]

                        key = weight_keys.get(vertex.index)
                        if key is None:
                            key = _weight_key(bl_mesh_ob, vertex, group_ids)
                            weight_keys[vertex.index] = key
                        weight_index = weight_lookup.get(key)
                        if weight_index is None:
                            weight_index = len(weight_table)
                            weight_lookup[key] = weight_index
                            weight_table.append(key)

                        uv = uv_layer.data[loop_index].uv if uv_layer else (0.0, 0.0)
                        uv = (uv[0], 1.0 - uv[1])  # V is flipped on import
                        key = (loop.vertex_index, normal_clusters[loop_index], uv, weight_index)
                        corner_id = corners.get(key)
                        if corner_id is None:
                            corner_id = len(corner_list)
                            corners[key] = corner_id
                            corner_list.append((
                                _zy_flip(*(matrix @ vertex.co)),
                                tuple((normal_matrix @ loop.normal).normalized()),
                                uv,
                                weight_index,
                                loop.vertex_index,
                            ))
                        triangle.append(corner_id)
                    triangles.append(tuple(triangle))

            if not triangles:
                continue

            strips = _strips_from_triangles(triangles)
            for strip in strips:
                for corner_id in strip:
                    position, normal, uv, weight_index, vertex_index = corner_list[corner_id]
                    positions.append(position)
                    normals.append(normal)
                    uvs.append(uv)
                    weight_indices.append(weight_index)
                    source_vertices.append((bl_mesh_ob, vertex_index))
            groups.append((bl_material, [len(strip) for strip in strips]))

    return groups, positions, normals, uvs, weight_indices, weight_table, source_vertices


def _normal_clusters(bl_mesh):
    """{loop index: cluster}, grouping a vertex's loops by normal direction.

    Two corners of one vertex are the same entry in the file only if they
    shade the same way, and comparing normals for equality does not survive
    the round trip: Blender keeps custom split normals in a compressed form,
    so loops the importer gave one identical normal read back differing
    slightly. Measured on a character mesh, every such spread was under 0.34
    degrees, while a genuine hard edge is a large angle - so an angular
    tolerance separates the two cleanly, where rounding coordinates into
    buckets splits pairs that happen to straddle a boundary.
    """
    clusters = {}
    representatives = {}
    for loop in bl_mesh.loops:
        found = representatives.setdefault(loop.vertex_index, [])
        for index, representative in enumerate(found):
            if representative.dot(loop.normal) >= NORMAL_MERGE_COSINE:
                clusters[loop.index] = index
                break
        else:
            found.append(loop.normal.copy())
            clusters[loop.index] = len(found) - 1
    return clusters


def _strips_from_triangles(triangles):
    """`triangles` (triples of corner ids) as triangle strips.

    A strip in this format carries no indices: it consumes the next `fcount`
    corners in order, and each new corner makes a triangle with the two
    before it, winding alternating (see _process_strip, which this inverts).
    So two triangles can share a corner only if they agree on everything
    that corner holds - position, normal, UV and weight - which is why the
    caller has already merged identical corners and passes ids rather than
    Blender loops. Across a UV seam nothing merges, so no strip crosses it,
    which is exactly right.

    Every corner is a whole vertex in the file, so a strip costs its
    triangles plus two, and fewer strips is the only saving there is. Strips
    are kept separate rather than stitched with degenerate triangles: the
    format allows any number of them per material, and stitching costs the
    same two corners a new strip does.

    Greedy, with the usual refinements: the next strip starts from the
    unused triangle with the fewest unused neighbours, so the edges of a
    patch are not stranded as single triangles; it is grown from each of the
    start triangle's three rotations, keeping the longest; and it is grown
    from both ends. Measured on the shipped models of four rooms and four
    character and enemy archives, this needs 1.56 and 1.39 corners per
    triangle where the shipped files use 1.63 and 1.40.
    """
    import heapq

    edges = {}
    for index, (a, b, c) in enumerate(triangles):
        for edge in ((a, b), (b, c), (c, a)):
            edges.setdefault(frozenset(edge), []).append(index)
    neighbours = [set() for _ in triangles]
    for owners in edges.values():
        for i in owners:
            neighbours[i].update(o for o in owners if o != i)
    used = [False] * len(triangles)
    # Unused neighbours per triangle, kept current as strips are taken.
    degree = [len(n) for n in neighbours]

    def extend(strip, taken, taken_set, flipped=False):
        """Grow `strip` at its end while a triangle on its last edge winds
        the way the next corner's parity needs; `flipped` inverts that
        rule, for a strip being grown reversed (see below)."""
        while True:
            a, b = strip[-2], strip[-1]
            forwards = (len(strip) % 2 == 0) is not flipped
            best = None
            for candidate in edges.get(frozenset((a, b)), ()):
                if used[candidate] or candidate in taken_set:
                    continue
                if _traverses(triangles[candidate], a, b) is forwards:
                    if best is None or degree[candidate] < degree[best]:
                        best = candidate
            if best is None:
                return
            taken.append(best)
            taken_set.add(best)
            strip.append(_third_corner(triangles[best], a, b))

    # Entries go stale as degrees drop; a popped one that no longer matches
    # is skipped, since its current degree was pushed when it changed.
    heap = [(degree[i], i) for i in range(len(triangles))]
    heapq.heapify(heap)
    strips = []
    while heap:
        d, start = heapq.heappop(heap)
        if used[start] or d != degree[start]:
            continue
        a, b, c = triangles[start]
        best_strip, best_taken = None, None
        for rotation in ((a, b, c), (b, c, a), (c, a, b)):
            strip, taken, taken_set = list(rotation), [start], {start}
            extend(strip, taken, taken_set)
            # Reversing an even strip keeps every triangle's winding, so it
            # simply grows at what was its start.
            if len(strip) % 2 == 0:
                strip.reverse()
                extend(strip, taken, taken_set)
            else:
                # Reversing an odd strip flips every triangle, so the
                # reversed one is extended with the winding rule flipped
                # too, and reversed back - which only restores the winding
                # if it stays odd, so an odd number of additions loses one.
                length = len(strip)
                strip.reverse()
                extend(strip, taken, taken_set, flipped=True)
                if (len(strip) - length) % 2:
                    strip.pop()
                    taken_set.discard(taken.pop())
                strip.reverse()
            if best_strip is None or len(taken) > len(best_taken):
                best_strip, best_taken = strip, taken
        for t in best_taken:
            used[t] = True
        for t in best_taken:
            for n in neighbours[t]:
                if not used[n]:
                    degree[n] -= 1
                    heapq.heappush(heap, (degree[n], n))
        strips.append(best_strip)
    return strips


def _traverses(triangle, first, second):
    """Whether `triangle` reads `first` immediately before `second`, taken
    round its own winding."""
    for i in range(3):
        if triangle[i] == first and triangle[(i + 1) % 3] == second:
            return True
    return False


def _third_corner(triangle, first, second):
    for corner in triangle:
        if corner != first and corner != second:
            return corner
    return triangle[0]


# What _bound_image found at a material input, when it found no image there.
SLOT_EMPTY = "empty"  # nothing is wired into the input
SLOT_UNRESOLVED = "unresolved"  # a texture node is, but it holds no image


def _bound_image(bl_material, input_name):
    """The image wired into `input_name` of the material's shader group, or
    SLOT_EMPTY / SLOT_UNRESOLVED when there is none.

    A material's texture references are bindings, not values, so a bound one
    lives in the node tree rather than in the material's custom properties -
    which is what makes swapping a texture in Blender an edit export can see.

    No image bound is not the same as no texture - see _serialize_material.
    """
    if not material_uses_nodes(bl_material):
        return SLOT_EMPTY
    found = SLOT_EMPTY
    for node in bl_material.node_tree.nodes:
        if node.type != "GROUP" or input_name not in node.inputs:
            continue
        for link in node.inputs[input_name].links:
            if not hasattr(link.from_node, "image"):
                continue
            image = link.from_node.image
            if image is None:
                # A node import made for a texture whose bytes it could not
                # find. It stands for the slot without saying which one.
                found = SLOT_UNRESOLVED
                continue
            return image
    return found


def _texture_slot(bl_material, input_name, app_id, slots=None):
    """The .tpl slot to write for the image wired into `input_name`, or
    SLOT_EMPTY / SLOT_UNRESOLVED when there is no image to read it off.

    `slots` ({image name: slot}) is what textures.TextureExport worked out,
    new slots included. Without it, the slot import recorded on the image is
    the answer, and an image albam did not import reads as 0xFF: still a
    binding, just one the format cannot express.
    """
    image = _bound_image(bl_material, input_name)
    if image in (SLOT_EMPTY, SLOT_UNRESOLVED):
        return image
    if slots and image.name in slots:
        return slots[image.name]
    custom_properties = image.albam_custom_properties.get_custom_properties_for_appid(app_id)
    index = custom_properties.tpl_index
    return index if 0 <= index < NO_TEXTURE else NO_TEXTURE


def _texture_export(bl_obj, bl_mesh_objs, bl_materials, app_id):
    """The textures.TextureExport for a model's materials."""
    bindings = []
    carried = {}
    for bl_material in bl_materials:
        if bl_material is None:
            continue
        custom_properties = bl_material.albam_custom_properties.get_custom_properties_for_appid(
            app_id)
        for field, input_name in _TEXTURE_SLOT_INPUTS:
            carried[(bl_material.name, field)] = getattr(custom_properties, field)
            image = _bound_image(bl_material, input_name)
            if image not in (SLOT_EMPTY, SLOT_UNRESOLVED):
                bindings.append((bl_material, field, image))
    mesh_properties = bl_mesh_objs[0].data.albam_custom_properties.get_custom_properties_for_appid(
        app_id)
    tpl_id = _catalog_export_tpl(bl_obj.name, mesh_properties.tpl_id)
    return TextureExport(app_id, bl_obj.name, tpl_id, bindings, carried)


def _catalog_export_tpl(model_name, tpl_id):
    """The .tpl to write a model's texture slots against: the catalog's
    (tpl_overrides) when it names one, else the one it was imported with.

    A scene imported before the catalog named a part's .tpl keeps the old
    choice: Ashley's face imported with the 4-slot head .tpl got its new
    textures at slots 4-5, which pl15 draws from its 7-slot one - hair."""
    from .textures import _find_vfile
    vfs = bpy.context.scene.albam.vfs
    imported = _find_vfile(tpl_id) if tpl_id else None
    if imported is None:
        return tpl_id
    root_id = imported.tree_node.root_id
    if model_name.endswith("_armature"):            # the export's object is the model's armature
        model_name = model_name[:-len("_armature")]
    part = next((vf for vf in vfs.file_list if vf.tree_node.root_id == root_id and
                 vf.display_name == model_name), None)
    known = _catalog_tpl(vfs, part) if part is not None else None
    return known.display_name if known is not None else tpl_id


# material_flag says which texture slots the game binds (see re4-uhd-bin.ksy):
# a slot holding a texture with its bit clear is ignored in game.
_SLOT_FLAG_BITS = (("bump_map", 0x01), ("opacity_map", 0x04), ("custom_specular_map", 0x10))


def _synced_material_flag(custom_properties, dst_material):
    """material_flag with the bit of every slot that gained a texture in
    Blender set, and of every slot that lost one cleared. Slots left as they
    came keep their bit untouched, so an unedited material is unchanged."""
    flag = dst_material.material_flag
    for field, bit in _SLOT_FLAG_BITS:
        before = getattr(custom_properties, field)
        after = getattr(dst_material, field)
        if before == NO_TEXTURE and after != NO_TEXTURE:
            flag |= bit
        elif before != NO_TEXTURE and after == NO_TEXTURE:
            flag &= ~bit
    return flag


def _serialize_material(dst_bin, bl_material, strip_lengths, app_id, slots=None):
    """One material plus the face-index block that follows it inline.

    Each strip becomes one entry of type 6, whose fcount is how many corners
    it consumes; the triangles it makes are that minus two. The count field
    holds the total, which is what the format stores there.
    """
    dst_material = dst_bin.Material(_parent=dst_bin, _root=dst_bin._root)
    for attribute in _MATERIAL_BYTE_FIELDS:
        setattr(dst_material, attribute, 0)
    for attribute in _MATERIAL_NO_TEXTURE_FIELDS:
        setattr(dst_material, attribute, NO_TEXTURE)

    if bl_material is not None:
        custom_properties = bl_material.albam_custom_properties.get_custom_properties_for_appid(
            app_id)
        # This writes the slot indices the material carries; the node tree
        # then overrides them wherever an image is actually bound.
        custom_properties.copy_custom_properties_to(dst_material)
        for field, input_name in _TEXTURE_SLOT_INPUTS:
            index = _texture_slot(bl_material, input_name, app_id, slots)
            if index == SLOT_UNRESOLVED:
                # The texture behind this slot could not be found on import,
                # so there is no image to read an index off and the carried
                # one is the only thing that knows it.
                continue
            if index == SLOT_EMPTY:
                if custom_properties.texture_slots_bound:
                    # This material's textures did resolve on import, so its
                    # image nodes stand for its slots: an input with nothing
                    # wired into it was emptied on purpose.
                    setattr(dst_material, field, NO_TEXTURE)
                # Otherwise nothing in Blender ever stood for these slots and
                # the carried indices stand.
                continue
            setattr(dst_material, field, index)
        dst_material.material_flag = _synced_material_flag(custom_properties, dst_material)

    dst_face_index = dst_bin.FaceIndex(_parent=dst_material, _root=dst_bin._root)
    strips = []
    for length in strip_lengths:
        strip = dst_bin.Strip(_parent=dst_face_index, _root=dst_bin._root)
        strip.ftype = FTYPE_TRIANGLE_STRIP
        strip.fcount = length
        strip._check()
        strips.append(strip)

    dst_face_index.strip_count = len(strips)
    dst_face_index.strips = strips
    dst_face_index.num_triangles = sum(length - 2 for length in strip_lengths)
    # buffer_size is measured from the strip_count word and padded to 16.
    body_size = 4 + len(strips) * 4
    dst_face_index.buffer_size = _align(body_size)
    dst_face_index.padding = b"\x00" * (dst_face_index.buffer_size - body_size)
    dst_face_index._check()

    dst_material.face_index = dst_face_index
    dst_material._check()
    return dst_material


def _serialize_bone_pairs(dst_bin, bl_mesh_objs, written_bone_ids):
    """The DBL_JNT block, from BONE_PAIRS_PROPERTY - see its comment.

    A line's three ids are resolved against this file's own bone table, so
    `written_bone_ids` is the ids that table is about to carry. A line naming
    anything else is dropped rather than written pointing at nothing.

    The table is character-wide, so every mesh object exported together
    carries the same lines: they are merged first-seen, the way
    _serialize_symmetry merges its mirrors, rather than written once per
    mesh sharing them.
    """
    dst_bone_pairs = dst_bin.BonePair(_parent=dst_bin, _root=dst_bin._root)
    dst_lines = []
    seen = set()
    for bl_mesh_ob in bl_mesh_objs:
        raw = bl_mesh_ob.get(BONE_PAIRS_PROPERTY) or ()
        for line in chunks(list(raw), 4):
            helper_id, bone_a_id, bone_b_id, percent = line
            if tuple(line) in seen:
                continue
            seen.add(tuple(line))
            if (helper_id not in written_bone_ids or
                    bone_a_id not in written_bone_ids or
                    bone_b_id not in written_bone_ids):
                print(f"[re4uhd] WARNING: dropping bone pair "
                      f"({helper_id}, {bone_a_id}, {bone_b_id}, {percent}) - "
                      f"a bone it names is not being exported")
                continue
            dst_line = dst_bin.PairLine(_parent=dst_bone_pairs, _root=dst_bin._root)
            dst_line.helper_bone_id = helper_id
            dst_line.bone_a_id = bone_a_id
            dst_line.bone_b_id = bone_b_id
            dst_line.percent = percent
            dst_line._check()
            dst_lines.append(dst_line)
    if not dst_lines:
        return None
    dst_bone_pairs.num_pair = len(dst_lines)
    dst_bone_pairs.line = dst_lines
    dst_bone_pairs._check()
    return dst_bone_pairs


def _serialize_symmetry(dst_bin, bl_mesh_objs, dst_bones, written_bone_ids):
    """The pXFlip mirror table, one entry per written bone in table order -
    see the .ksy comment on `symmetry`. A mirror target is an id in this
    file's own bone table, so one pointing outside `written_bone_ids` comes
    back as NO_MIRROR_BONE, the same as a bone the source never paired.

    The table is positional in the file - row i belongs to bin.bones[i] -
    and a bone id can repeat there (a known RE4UHD quirk, see PR #297), so
    it is never safe to key a lookup by id alone: two different rows can
    share one id and disagree. What breaks that tie here is
    _build_armature's own collapse, `{b.bone_id: b for b in bin.bones}` -
    only the LAST occurrence of a repeated id becomes that id's Blender
    bone, carrying that occurrence's rest position and parent. `mirrors`
    below applies the identical last-occurrence-wins rule, so the mirror
    written for a bone always comes from the same source row as everything
    else about that bone. When a source file's own table lists one id
    twice with different data, only that last row's data survives the
    round trip at all - a limitation of the bone table itself (the same
    duplicate-id class as issue #265), not something this function can
    recover on its own.

    Across mesh objects the rule is the other one: their tables are partial
    and differ, so a mesh whose own table simply does not pair a bone must
    not blank out a mirror another mesh does carry. Each object resolves
    its own table first, then merges in preferring a real value over
    NO_MIRROR_BONE, the way _own_bone_parents and _serialize_bone_pairs
    already union partial tables.
    """
    mirrors = {}
    for bl_mesh_ob in bl_mesh_objs:
        own_ids = bl_mesh_ob.get(BONE_IDS_PROPERTY)
        own_mirrors = bl_mesh_ob.get(BONE_MIRROR_IDS_PROPERTY)
        if not own_ids or not own_mirrors:
            continue
        own = {}
        for bone_id, mirror_id in zip(own_ids, own_mirrors):
            own[bone_id] = mirror_id
        for bone_id, mirror_id in own.items():
            if mirrors.get(bone_id, NO_MIRROR_BONE) == NO_MIRROR_BONE:
                mirrors[bone_id] = mirror_id
    if not mirrors or not dst_bones:
        return None

    dst_symmetry = dst_bin.Symmetry(_parent=dst_bin, _root=dst_bin._root)
    dst_symmetry.num_bones = len(dst_bones)
    dst_symmetry.mirror_bone_ids = [
        mirror_id if (mirror_id := mirrors.get(bone.bone_id, NO_MIRROR_BONE)) in written_bone_ids
        else NO_MIRROR_BONE
        for bone in dst_bones
    ]
    dst_symmetry._check()
    return dst_symmetry


def _serialize_morph_group(dst_bin, dst_morphs, entries):
    dst_group = dst_bin.MorphGroup(_parent=dst_morphs, _root=dst_bin._root)
    dst_group.count = len(entries)
    dst_body = dst_bin.MorphGroupBody(_parent=dst_group, _root=dst_bin._root)
    dst_vertices = []
    for corner_index, dx, dy, dz in entries:
        dst_vertex = dst_bin.MorphVertex(_parent=dst_body, _root=dst_bin._root)
        dst_position = dst_bin.Vec3s2(_parent=dst_vertex, _root=dst_bin._root)
        dst_position.x, dst_position.y, dst_position.z = dx, dy, dz
        dst_position._check()
        dst_vertex.id = corner_index
        dst_vertex.position = dst_position
        dst_vertex._check()
        dst_vertices.append(dst_vertex)
    dst_body.vertices = dst_vertices
    dst_body._check()
    dst_group.body = dst_body
    return dst_group


def _serialize_morphs(dst_bin, bl_mesh_objs, source_vertices, extra_scale, armature=None):
    """Shape keys beyond Basis as morph groups - see the .ksy comments on
    morph_block / morph_group / morph_group_body.

    One group per shape key name. The game addresses a morph by its group
    index, so a key named the way import names one ("000", "001", ..., see
    _build_shape_keys) is written at that index, whichever mesh it is found
    on first and wherever it sits in key_blocks. An index no key claims is
    an empty group rather than a reason to renumber every key after it; any
    other name follows the numbered ones, in the order first found. Within a group,
    one entry per corner whose source vertex moved in that key - `id` is the
    corner's own index into the model's flat per-corner arrays, exactly what
    building `positions` already gave it (see _collect_geometry).
    """
    numbered = {}
    others = []
    for bl_mesh_ob in bl_mesh_objs:
        keys = bl_mesh_ob.data.shape_keys
        if not keys:
            continue
        for key in keys.key_blocks[1:]:
            if key.name.isdigit():
                numbered.setdefault(int(key.name), key.name)
            elif key.name not in others:
                others.append(key.name)
    if not numbered and not others:
        return None
    names = [numbered.get(index) for index in range(max(numbered, default=-1) + 1)]
    names += others

    corners_by_vertex = {}
    for corner_index, source in enumerate(source_vertices):
        corners_by_vertex.setdefault(source, []).append(corner_index)

    dst_morphs = dst_bin.MorphBlock(_parent=dst_bin, _root=dst_bin._root)
    clamped = False
    dst_groups = []
    for name in names:
        entries = []
        for bl_mesh_ob in bl_mesh_objs:
            keys = bl_mesh_ob.data.shape_keys
            if name is None or not keys or name not in keys.key_blocks:
                continue
            # A delta is the difference of two positions, so it goes through
            # the linear part of the same transform _collect_geometry bakes
            # into those positions - relative to the armature, as there.
            matrix = bl_mesh_ob.matrix_world
            if armature:
                matrix = armature.matrix_world.inverted_safe() @ matrix
            matrix = matrix.to_3x3()
            basis = keys.key_blocks[0]
            shape_key = keys.key_blocks[name]
            for vertex in bl_mesh_ob.data.vertices:
                basis_co = basis.data[vertex.index].co
                shape_co = shape_key.data[vertex.index].co
                if shape_co == basis_co:
                    continue
                delta = matrix @ (shape_co - basis_co)
                raw = _zy_flip(delta.x, delta.y, delta.z)
                deltas = [round(v * extra_scale) for v in raw]
                if any(v < MORPH_DELTA_MIN or v > MORPH_DELTA_MAX for v in deltas):
                    clamped = True
                dx, dy, dz = (max(MORPH_DELTA_MIN, min(MORPH_DELTA_MAX, v)) for v in deltas)
                for corner_index in corners_by_vertex.get((bl_mesh_ob, vertex.index), ()):
                    entries.append((corner_index, dx, dy, dz))
        dst_groups.append(_serialize_morph_group(dst_bin, dst_morphs, entries))

    if clamped:
        print("[re4uhd] WARNING: a morph delta exceeded what vertex_scale allows "
              "and was clamped")

    dst_morphs.num_morph_groups = len(dst_groups)
    dst_morphs.morph_groups = dst_groups

    offset = MORPH_GROUP_ENTRY_SIZE * len(dst_groups)
    for dst_group in dst_groups:
        dst_group.offset = offset
        offset += MORPH_VERTEX_SIZE * len(dst_group.body.vertices)
        dst_group._check()
    dst_morphs._check()
    return dst_morphs


# The color attribute a model's vertex colours are imported into and exported
# from. Only models whose header sets BIN_FLAG_VERTEX_COLORS use them - in
# shipped files, a few of the models a room is built from, where they appear
# to carry baked lighting - and every other model stores zeros or white there.
VERTEX_COLOR_ATTRIBUTE = "albam_vertex_color"


def _build_vertex_colors(bl_mesh, colors):
    """One colour per vertex: import builds a Blender vertex per file vertex
    (see build_blender_model), so the file's array maps onto them as is."""
    if len(colors) < len(bl_mesh.vertices):
        # Not seen in a shipped file; the colours are left out rather than
        # half applied.
        return
    attribute = bl_mesh.color_attributes.new(VERTEX_COLOR_ATTRIBUTE, "BYTE_COLOR", "POINT")
    values = []
    for color in colors[:len(bl_mesh.vertices)]:
        values.extend((color.r / 255, color.g / 255, color.b / 255, color.a / 255))
    # color_srgb is the one that round-trips a byte colour's stored values.
    attribute.data.foreach_set("color_srgb", values)


def _vertex_colors(dst_bin, source_vertices, default):
    """A colour entry per corner, from the colour attribute of the vertex the
    corner was built from, or `default` (r, g, b, a) where there is none."""
    dst_colors = []
    for bl_mesh_ob, vertex_index in source_vertices:
        attribute = bl_mesh_ob.data.color_attributes.get(VERTEX_COLOR_ATTRIBUTE)
        if attribute is not None and attribute.domain == "POINT":
            rgba = tuple(round(c * 255) for c in attribute.data[vertex_index].color_srgb)
        else:
            rgba = default
        dst_color = dst_bin.Rgba(_parent=dst_bin, _root=dst_bin._root)
        dst_color.r, dst_color.g, dst_color.b, dst_color.a = rgba
        dst_color._check()
        dst_colors.append(dst_color)
    return dst_colors


def export_room_model(bl_mesh, template_bytes, app_id="re4uhd"):
    """A model embedded in a room's .smd, written from `bl_mesh` (a mesh
    datablock), as bytes - see scenario.export_smd.

    Room models are written in their own space, the mesh's coordinates as
    they are: where the model stands is the entry placing it, not something
    baked into its vertices. Every one of them carries a single bone at the
    origin, which import drops along with the armature, and the shipped
    model being replaced (`template_bytes`) is what says what that bone, the
    weights, the flags and the weight-index buffers were; they are kept from
    it as they are. Vertex colours come from VERTEX_COLOR_ATTRIBUTE where the
    model uses them, and are otherwise zero, as shipped room models store.
    """
    from mathutils import Matrix

    template = Re4UhdBin.from_bytes(template_bytes)
    template._read()
    if template.header.offset_morphs:
        raise AlbamCheckFailure(
            f"{bl_mesh.name} is a room model with morphs, which albam can't write yet",
        )
    bl_mesh_ob = bpy.data.objects.new("__albam_room_model__", bl_mesh)
    try:
        (groups, positions, normals, uvs, _weight_indices,
         _weight_table, source_vertices) = _collect_geometry(
            [bl_mesh_ob], None, matrix=Matrix.Identity(4))
        num_vertices = len(positions)
        if num_vertices > MAX_VERTICES:
            raise AlbamCheckFailure(
                f"{bl_mesh.name} has too much geometry to export: {num_vertices} face "
                f"corners, and the format counts them in 16 bits",
                solution="Reduce the polygon count, or split the model",
            )

        dst_bin = Re4UhdBin()
        dst_bin.header = _serialize_header(dst_bin, bl_mesh_ob)
        dst_bin.bones = []
        for bone in template.bones:
            dst_bone = dst_bin.Bone(_parent=dst_bin, _root=dst_bin._root)
            for attribute in ("bone_id", "parent", "filler", "x", "y", "z"):
                setattr(dst_bone, attribute, getattr(bone, attribute))
            dst_bone._check()
            dst_bin.bones.append(dst_bone)
        dst_bin.weights = _serialize_weights(dst_bin, [
            (tuple(w.bone_ids), tuple(w.weights), w.count) for w in (template.weights or [])])
        dst_bin.vertex_positions = _serialize_vec3s(dst_bin, positions)
        dst_bin.normals = _serialize_normals(dst_bin, normals)
        dst_bin.texcoords = _serialize_uvs(dst_bin, uvs)
        if template.header.offset_index_buffer:
            dst_bin.indexes = [0] * num_vertices
            dst_bin.indexes2 = [0] * num_vertices
        uses_colors = bool(template.header.flags & BIN_FLAG_VERTEX_COLORS)
        dst_bin.vertex_colors = _vertex_colors(
            dst_bin, source_vertices, (255, 255, 255, 255) if uses_colors else (0, 0, 0, 0))
        dst_bin.materials = [_serialize_material(dst_bin, bl_material, strip_lengths, app_id)
                             for bl_material, strip_lengths in groups]
        return _layout_and_write(dst_bin, num_vertices, template_header=template.header)
    finally:
        bpy.data.objects.remove(bl_mesh_ob)


def _meshes_to_write(bl_mesh_objs, part=None):
    """The meshes of a part to write, the one carrying the game's record of
    the part first.

    The header, the bone table and the slot count are read off the first
    mesh. Children come in name order, so a modder's "AHolster" or "ASkin"
    sorted ahead of the imported "pl16_000.bin.000" and Ada's body was
    written with no bones at all (Leon's "pl00_002Gas.bin" happened to sort
    after his original). The imported mesh - the one with a bone table
    record - goes first; if it is hidden and "Export only visible meshes" is
    on, it is not written, and its record is handed to the first mesh that is.
    """
    import os
    recorded = [m for m in bl_mesh_objs if m.get(BONE_IDS_PROPERTY)]
    # A modder's mesh can carry another part's record (made from a copy of
    # pl16_000, it then went into pl16_010): Ada's pl16_010 was written with
    # pl16_000's bone parents - its repeated bone 9, a root, re-parented -
    # and the game crashed. The part's own imported mesh is named after the
    # part's file ("pl16_010.bin", "pl16_010.bin.002"); its record wins.
    rel = getattr(getattr(part, "albam_asset", None), "relative_path", "") or ""
    part_file = os.path.basename(rel.replace("\\", "/")).lower()
    own = [m for m in recorded if part_file and m.name.lower().startswith(part_file)]
    template = (own or recorded or [None])[0]
    settings = getattr(getattr(bpy.context.scene, "albam", None), "export_settings", None)
    meshes = list(bl_mesh_objs)
    if getattr(settings, "export_visible", False):
        shown = [m for m in meshes if m.visible_get()]
        if shown:
            meshes = shown
    meshes.sort(key=lambda m: (m is not template, not m.get(BONE_IDS_PROPERTY)))
    if template is not None and meshes[0] is not template:
        _take_part_record(template, meshes[0])
    if template is not None:
        # Every other mesh's record is read too (tables are unioned): a
        # foreign one would add its parents for the ids it shares.
        for m in meshes[1:]:
            if m is not template and m.get(BONE_IDS_PROPERTY) and m not in own:
                for key in [k for k in m.keys() if k.startswith("cie.bone")]:
                    del m[key]
    return meshes


def _take_part_record(src, dst):
    """Give `dst` the part's record carried by `src`, replacing whatever
    record `dst` had (another part's, when it was made from a copy)."""
    from .assembly import copy_part_properties
    for key in [k for k in dst.keys() if k.startswith("cie.")]:
        del dst[key]
    copy_part_properties(src, dst)


@blender_registry.register_export_function(app_id="re4uhd", extension="bin")
def export_bin(bl_obj):
    """Serialize a Blender object back to a mesh .bin.

    Everything written comes from what is in Blender now - geometry, normals,
    UVs, the armature and its weights - so an edit made there is what lands in
    the file. The handful of header words Blender has nowhere to keep (build
    stamps, the morph divisor, the TPL slot count) are carried on the mesh's
    own albam custom properties, put there at import time.
    """
    asset = bl_obj.albam_asset
    app_id = asset.app_id

    bl_mesh_objs = [bl_obj] if bl_obj.type == "MESH" else [
        child for child in bl_obj.children_recursive if child.type == "MESH"]
    if not bl_mesh_objs:
        raise AlbamCheckFailure(
            f"{bl_obj.name} has no mesh to export",
            details="A RE4UHD model is exported from a mesh object, or from an "
                    "armature or empty with mesh children",
            solution="Select the imported model's armature, or its mesh",
        )

    all_meshes = bl_mesh_objs
    bl_mesh_objs = _meshes_to_write(bl_mesh_objs, bl_obj)
    # The part's armature, from the meshes written first, then from any mesh
    # of the part - a hidden original still says which armature it follows.
    _, armature = next((c for c in map(_classify_mesh_ob, list(bl_mesh_objs) + list(all_meshes))
                        if c[1] is not None), (None, None))
    if armature is None and bl_obj.type == "ARMATURE":
        armature = bl_obj

    (groups, positions, normals, uvs, weight_indices,
     weight_table, source_vertices) = _collect_geometry(bl_mesh_objs, armature)
    if armature and len(weight_table) > SHIPPED_MAX_WEIGHT_MAPS:
        # Past 255 combinations Leon's RE8 body broke into hundreds of pieces
        # in game: fitted here as Export Character ARC does, so a part
        # imported and exported on its own gets the same.
        from .replace import fit_weights
        fit_weights([o for o in bl_mesh_objs if o.vertex_groups])
        (groups, positions, normals, uvs, weight_indices,
         weight_table, source_vertices) = _collect_geometry(bl_mesh_objs, armature)
    from .assembly import flat_shading_note
    flat = flat_shading_note(bl_mesh_objs)
    if flat:
        warnings.warn(flat, AlbamExportWarning)

    num_vertices = len(positions)
    if num_vertices > MAX_VERTICES:
        raise AlbamCheckFailure(
            f"{bl_obj.name} has too much geometry to export: {num_vertices} face "
            f"corners, and the format counts them in 16 bits",
            details=f"The limit is {MAX_VERTICES}. Corners are shared along a triangle "
                    f"strip but never across a UV seam or a shading split, so a mesh "
                    f"needs somewhere between one and three per triangle.",
            solution=(f"{flat}. " if flat else "") + (
                "For a character imported whole, use Export Character ARC with \"Don't group meshes by "
                "vertex format\": accessories go whole into parts of their own. Otherwise reduce the "
                "polygon count"),
        )

    if armature:
        _warn_weight_map_budget(bl_obj.name, len(weight_table))

    dst_bin = Re4UhdBin()
    dst_bin.header = _serialize_header(dst_bin, bl_mesh_objs[0])
    dst_bin.bones = (
        _serialize_bones(dst_bin, armature, _weighted_bone_ids(weight_table),
                         _own_bone_table(bl_mesh_objs))
        if armature else [])
    # No armature means nothing to weight against, and a shipped model
    # without bones carries no weight block at all.
    dst_bin.weights = _serialize_weights(dst_bin, weight_table) if armature else []
    dst_bin.vertex_positions = _serialize_vec3s(dst_bin, positions)
    dst_bin.normals = _serialize_normals(dst_bin, normals)
    dst_bin.texcoords = _serialize_uvs(dst_bin, uvs)
    if armature:
        dst_bin.indexes = list(weight_indices)
        dst_bin.indexes2 = list(weight_indices)
    dst_bin.vertex_colors = _serialize_colors(dst_bin, num_vertices)
    textures = _texture_export(bl_obj, bl_mesh_objs, [m for m, _ in groups], app_id)
    if textures.num_slots is not None:
        dst_bin.header.num_tpl = max(dst_bin.header.num_tpl, textures.num_slots)
        _propagate_num_tpl(bl_mesh_objs[0], textures.num_slots, app_id)
    dst_bin.materials = [
        _serialize_material(dst_bin, bl_material, strip_lengths, app_id, textures.slots)
        for bl_material, strip_lengths in groups]

    # Left unassigned rather than assigned None when there is nothing to
    # write - these are conditional Kaitai instances, and the generated
    # writer only walks what is set. A model with none of the three simply
    # gets 0 offsets and clear flags, the same as a shipped model without
    # them.
    extra_scale = 2 ** dst_bin.header.vertex_scale
    dst_morphs = _serialize_morphs(dst_bin, bl_mesh_objs, source_vertices, extra_scale, armature)
    if dst_morphs:
        dst_bin.morphs = dst_morphs
    if armature:
        # The DBL_JNT and symmetry blocks name bones by id, and the game
        # resolves those against this file's own bone table - so they are
        # checked against the ids that table actually writes.
        written_bone_ids = {bone.bone_id for bone in dst_bin.bones}
        dst_bone_pairs = _serialize_bone_pairs(dst_bin, bl_mesh_objs, written_bone_ids)
        if dst_bone_pairs:
            dst_bin.bone_pairs = dst_bone_pairs
        dst_symmetry = _serialize_symmetry(dst_bin, bl_mesh_objs, dst_bin.bones, written_bone_ids)
        if dst_symmetry:
            dst_bin.symmetry_table = dst_symmetry

    data_bytes = _layout_and_write(dst_bin, num_vertices)
    return [VirtualFileData(app_id, asset.relative_path, data_bytes=data_bytes)] + textures.vfiles


# The most distinct weight maps (bone/weight combinations) a shipped model
# carries: measured over all 2726 mesh .bin files of an install's
# Em/*.udas.lfs archives, the maximum is exactly 255 and none exceed it. The
# format can store more (num_weights2), but the unpatched game is reported
# to crash past this; memory patches (re4_tweaks-era DLLs) lift it.
SHIPPED_MAX_WEIGHT_MAPS = 255


def _warn_weight_map_budget(name, count):
    """Warn - not refuse - when a model needs more weight maps than any
    shipped one: it may still be wanted by someone running a memory patch."""
    if count <= SHIPPED_MAX_WEIGHT_MAPS:
        return
    warnings.warn(
        f"{name} uses {count} distinct bone-weight combinations; no model the game "
        f"ships uses more than {SHIPPED_MAX_WEIGHT_MAPS}, and the unpatched game is "
        f"reported to crash past that. Reduce it (fewer influences per vertex, "
        f"quantize weights, or split the mesh) unless you run a memory patch.",
        AlbamExportWarning,
    )


def _propagate_num_tpl(bl_mesh_ob, num_slots, app_id):
    """Raise the recorded slot count of every model sharing this one's .tpl.

    A .tpl that gained slots is one file shared by all the models that
    address it, and each of them states the count in its own header. Only
    raising it on the model that added the texture left its siblings with the
    old count, which can make choose_tpl pair them with the wrong .tpl on
    re-import (#395). Siblings exported after this one now write the new
    count; one exported before it in the same session needs exporting again,
    which is what the returned names are for.
    """
    own = bl_mesh_ob.data.albam_custom_properties.get_custom_properties_for_appid(app_id)
    tpl_id = own.tpl_id
    own.num_tpl = max(own.num_tpl, num_slots)
    raised = []
    if not tpl_id:
        return raised
    for mesh in bpy.data.meshes:
        if mesh == bl_mesh_ob.data or not getattr(mesh, "albam_custom_properties", None):
            continue
        try:
            props = mesh.albam_custom_properties.get_custom_properties_for_appid(app_id)
        except Exception:
            continue
        if getattr(props, "tpl_id", "") == tpl_id and props.num_tpl < num_slots:
            props.num_tpl = num_slots
            raised.append(mesh.name)
    if raised:
        print(f"[re4uhd] {tpl_id} now has {num_slots} slots; raised num_tpl on {raised}")
    return raised


def _serialize_header(dst_bin, bl_mesh_ob):
    """The header, with counts and offsets left at 0 for _layout_and_write."""
    header = dst_bin.UhdBinHeader(_parent=dst_bin, _root=dst_bin._root)
    for attribute in ("offset_bones", "unk_00", "unk_01", "offset_vertex_colors",
                      "offset_vertex_texcoord", "offset_weights", "num_weights",
                      "num_bones", "num_materials", "offset_materials",
                      "flags", "num_tpl", "vertex_scale",
                      "unk_02", "num_weights2", "offset_morphs",
                      "offset_vertex_position", "offset_vertex_normals",
                      "num_vertices", "num_vertex_normals", "version_flags",
                      "offset_bonepairs", "offset_adjacents", "offset_index_buffer",
                      "offset_index_buffer2"):
        setattr(header, attribute, 0)

    custom_properties = bl_mesh_ob.data.albam_custom_properties.get_custom_properties_for_appid(
        "re4uhd")
    header.vertex_scale = custom_properties.vertex_scale
    header.num_tpl = custom_properties.num_tpl
    return header


def _own_bone_table(bl_mesh_objs):
    """{bone id: [(parent, offset), ...]} as the model's own table had it.

    One pair per time the table named that id, in the order it named them,
    and `offset` is that entry's raw (x, y, z) or None where the model did
    not record one. Recorded on import (see BONE_IDS_PROPERTY) because a bone
    nothing is weighted to is in nothing else on the Blender side, while the
    file it came from listed it, and because two entries can share an id -
    which the armature, holding one bone per id, cannot express. Anything
    since weighted to a bone this does not name is still written: the table
    is the union of the two.

    A scene saved before offsets were recorded has ids and parents but no
    offsets, and gets None for every one of them. Its repeats are then
    written from the one bone the scene has for that id - not what each
    entry came in with, but every entry is at least there, and re-importing
    the model records them properly.
    """
    table = {}
    for bl_mesh_ob in bl_mesh_objs:
        ids = list(bl_mesh_ob.get(BONE_IDS_PROPERTY) or ())
        parents = list(bl_mesh_ob.get(BONE_PARENTS_PROPERTY) or ())
        offsets = list(bl_mesh_ob.get(BONE_OFFSETS_PROPERTY) or ())
        counted = {}
        for index, bone_id in enumerate(ids):
            occurrence = counted.get(bone_id, 0)
            counted[bone_id] = occurrence + 1
            entries = table.setdefault(bone_id, [])
            # Several meshes exporting as one model are merged the way their
            # bone ids always were: the first to describe an occurrence is
            # the one that describes it.
            if occurrence != len(entries):
                continue
            parent = parents[index] if index < len(parents) else None
            offset = (tuple(offsets[index * 3:index * 3 + 3])
                      if len(offsets) >= index * 3 + 3 else None)
            entries.append((parent, offset))
    return table


def _weighted_bone_ids(weight_table):
    """Every bone id the weights about to be written name."""
    used = set()
    for bone_ids, _percents, count in weight_table:
        used.update(bone_ids[:count])
    return used


def _serialize_weights(dst_bin, weight_table):
    dst_weights = []
    for bone_ids, percents, count in weight_table:
        dst_weight = dst_bin.FmtbinWeight(_parent=dst_bin, _root=dst_bin._root)
        dst_weight.bone_ids = list(bone_ids)
        dst_weight.weights = list(percents)
        dst_weight.count = count
        dst_weight.unk00 = 0
        dst_weight._check()
        dst_weights.append(dst_weight)
    return dst_weights


def _serialize_vec3s(dst_bin, vectors):
    dst_vectors = []
    for x, y, z in vectors:
        dst_vector = dst_bin.Vec3(_parent=dst_bin, _root=dst_bin._root)
        dst_vector.x, dst_vector.y, dst_vector.z = x, y, z
        dst_vector._check()
        dst_vectors.append(dst_vector)
    return dst_vectors


def _serialize_normals(dst_bin, normals):
    """Normals, scaled the way the shipped files carry them.

    They are unit vectors multiplied by a large constant - measured at about
    5.42e11 across real models, matching GLOBAL_NORMAL_FIX_EXTENDED. Import
    divides by the vector's own length so the scale doesn't matter coming in,
    but the game is handed these directly, so they go out at the scale it
    ships.
    """
    dst_normals = []
    for normal in normals:
        dst_normal = dst_bin.Vec3(_parent=dst_bin, _root=dst_bin._root)
        _encode_normal(dst_normal, Vector(normal), extended=True)
        dst_normal._check()
        dst_normals.append(dst_normal)
    return dst_normals


def _serialize_uvs(dst_bin, uvs):
    dst_uvs = []
    for u, v in uvs:
        dst_uv = dst_bin.Uv(_parent=dst_bin, _root=dst_bin._root)
        dst_uv.u, dst_uv.v = u, v
        dst_uv._check()
        dst_uvs.append(dst_uv)
    return dst_uvs


def _serialize_colors(dst_bin, count):
    """A white vertex-colour entry per corner.

    Every shipped model has a non-zero colour offset even though none of them
    sets the flag that says the colours are used, so the block is written to
    keep the layout shipped files have rather than for anything to read.
    """
    dst_colors = []
    for _ in range(count):
        dst_color = dst_bin.Rgba(_parent=dst_bin, _root=dst_bin._root)
        dst_color.a = dst_color.r = dst_color.g = dst_color.b = 255
        dst_color._check()
        dst_colors.append(dst_color)
    return dst_colors


def _layout_and_write(dst_bin, num_vertices, template_header=None):
    """Place every block, fill in the header, and serialize.

    Offsets are all explicit in the header, so the file's layout is ours to
    choose rather than something to reproduce; blocks go in the order shipped
    files use them, each aligned to 16. The header is a fixed 0x60 here - the
    format allows 0x40, which stops before the four trailing offsets, and
    0x50, which is exactly those four present - and writing the largest means
    never having to decide.

    `template_header`, when given, is the header of the shipped model this
    one replaces, and its flags, version and weight-index buffers are kept
    rather than derived: a room model sets flag bits nothing here derives
    (see BIN_FLAG_VERTEX_COLORS) and carries weight-index buffers without a
    weight table (see export_room_model).
    """
    header = dst_bin.header
    header.num_bones = len(dst_bin.bones)
    header.num_materials = len(dst_bin.materials)
    header.num_vertices = num_vertices
    header.num_vertex_normals = num_vertices

    weight_count = len(dst_bin.weights)
    # num_weights is the u1 count the game reads while it fits; num_weights2
    # is the u2 that takes over past 255.
    header.num_weights = weight_count if weight_count <= 255 else weight_count & 0xFF
    header.num_weights2 = weight_count

    # 0x80000000 is what marks the file as a mesh at all; the other two flag
    # bits and the build stamp go with whichever of the bone-pair and
    # symmetry blocks are actually written - see the header's own comments.
    has_bone_pairs = bool(getattr(dst_bin, "bone_pairs", None))
    has_symmetry = bool(getattr(dst_bin, "symmetry_table", None))
    header.flags = (BIN_FLAG_IS_MESH |
                    (BIN_FLAG_BONEPAIRS if has_bone_pairs else 0) |
                    (BIN_FLAG_ADJACENCY if has_symmetry else 0))
    tagged = has_bone_pairs or has_symmetry
    header.version_flags = VERSION_FLAGS_WITH_TAGS if tagged else VERSION_FLAGS_PLAIN
    header.unk_01 = UNK_01_WITH_TAGS if tagged else UNK_01_PLAIN
    if template_header is not None:
        header.flags = template_header.flags
        header.version_flags = template_header.version_flags
        header.unk_01 = template_header.unk_01

    offset = HEADER_SIZE
    header.offset_bones = HEADER_SIZE
    offset = _align(offset + len(dst_bin.bones) * BONE_SIZE)

    header.offset_weights = offset if dst_bin.weights else 0
    offset = _align(offset + weight_count * WEIGHT_SIZE)

    has_morphs = bool(getattr(dst_bin, "morphs", None))
    header.offset_morphs = offset if has_morphs else 0
    if has_morphs:
        morph_groups = dst_bin.morphs.morph_groups
        # The leading u4 num_morph_groups, then the group table, then the
        # bodies the table points at.
        morph_block_size = (4 + MORPH_GROUP_ENTRY_SIZE * len(morph_groups) +
                            sum(MORPH_VERTEX_SIZE * len(g.body.vertices) for g in morph_groups))
        offset = _align(offset + morph_block_size)

    header.offset_bonepairs = offset if has_bone_pairs else 0
    if has_bone_pairs:
        offset = _align(offset + 4 + BONE_PAIR_LINE_SIZE * len(dst_bin.bone_pairs.line))

    header.offset_adjacents = offset if has_symmetry else 0
    if has_symmetry:
        offset = _align(offset + 4 + 2 * len(dst_bin.symmetry_table.mirror_bone_ids))

    header.offset_vertex_position = offset
    offset = _align(offset + num_vertices * VEC3_SIZE)

    # The two weight-index arrays only mean anything alongside a weight
    # table, and shipped models without one leave their offsets at 0. They
    # hold the same values as each other: no shipped model was found where
    # the second differs from the first.
    weighted = bool(dst_bin.weights) or bool(
        template_header is not None and template_header.offset_index_buffer)
    header.offset_index_buffer = offset if weighted else 0
    if weighted:
        offset = _align(offset + num_vertices * INDEX_SIZE)

    header.offset_vertex_normals = offset
    offset = _align(offset + num_vertices * VEC3_SIZE)

    header.offset_index_buffer2 = offset if weighted else 0
    if weighted:
        offset = _align(offset + num_vertices * INDEX_SIZE)

    header.offset_vertex_colors = offset
    offset = _align(offset + num_vertices * RGBA_SIZE)

    header.offset_vertex_texcoord = offset
    offset = _align(offset + num_vertices * UV_SIZE)

    header.offset_materials = offset
    for dst_material in dst_bin.materials:
        offset += MATERIAL_SIZE + 8 + dst_material.face_index.buffer_size
    total_size = _align(offset)

    header._check()
    dst_bin._check()
    stream = KaitaiStream(BytesIO(bytearray(total_size)))
    dst_bin._write(stream)
    return stream.to_byte_array()
