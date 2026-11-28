from ..exceptions import AlbamCheckFailure
from collections import namedtuple, deque
from copy import deepcopy
import math

import bpy


BoundingBox = namedtuple('bounding_box', (
    'min_x', 'min_y', 'min_z',
    'max_x', 'max_y', 'max_z',
))


def get_action_channels(action, slot_name):
    """The container a freshly-created action keeps its fcurves and groups
    in, across every Blender version this addon supports.

    Blender 4.4 moved both behind an action's layers and slots, and 5.0
    removed the flat Action.fcurves/Action.groups shortcuts altogether - the
    container returned here (the action itself, or a channelbag) exposes the
    same .fcurves.new()/.groups API either way, so a caller doesn't need its
    own version check. `slot_name` only matters on 4.4+, where a slot names
    the datablock (e.g. an armature) the channels animate.
    """
    if hasattr(action, "fcurves"):
        return action
    slot = action.slots.new(id_type='OBJECT', name=slot_name)
    strip = action.layers.new("Layer").strips.new(type='KEYFRAME')
    return strip.channelbag(slot, ensure=True)


def strip_triangles_to_triangles_list(strip_indices_array):
    indices = []

    for i in range(2, len(strip_indices_array)):
        a = strip_indices_array[i - 2]
        b = strip_indices_array[i - 1]
        c = strip_indices_array[i]
        if a != b and a != c and b != c:
            if i % 2 == 0:
                indices.extend((a, b, c))
            else:
                indices.extend((c, b, a))
    if not indices:
        return list(strip_indices_array)
    return indices


def _triangle_edge_keys(triangle):
    a, b, c = triangle
    return (
        tuple(sorted((a, b))),
        tuple(sorted((b, c))),
        tuple(sorted((c, a))),
    )


def triangles_list_to_triangles_strip(triangles):
    """
    Convert a flat list of triangles (3-tuples of vertex indices, already
    triangulated) into one or more triangle strips, joined by degenerate
    triangles into a single index list.
    Takes plain vertex-index triangles rather than a blender mesh object, so
    the caller controls what a "vertex index" means (e.g. a post-split index
    that is no longer 1:1 with `mesh.vertices`).
    Based on a paper by Pierre Terdiman: http://www.codercorner.com/Strips.htm
    """
    # TODO: Fix changing of face orientation in some cases (see tests)
    triangles = [tuple(t) for t in triangles]
    edges_faces = {}
    current_strip = []
    strips = []
    joined_strips = []
    faces_indices = deque(range(len(triangles)))
    done_faces_indices = set()
    current_face_index = faces_indices.popleft()
    process_faces = True

    for face_index, triangle in enumerate(triangles):
        for edge in _triangle_edge_keys(triangle):
            edges_faces.setdefault(edge, set()).add(face_index)

    while process_faces:
        current_face_verts = triangles[current_face_index]
        strip_indices = [v for v in current_face_verts if v not in current_strip[-2:]]
        if current_strip:
            face_to_add = tuple(current_strip[-2:]) + tuple(strip_indices)
            if face_to_add != current_face_verts and face_to_add != tuple(reversed(current_face_verts)):
                # we arrived here because the current face shares and edge with the face in the strip
                # however, if we just add the verts, we would be changing the direction of the face
                # so we create a degenerate triangle before adding to it to the strip
                current_strip.append(current_strip[-2])
        current_strip.extend(strip_indices)
        done_faces_indices.add(current_face_index)

        next_face_index = None
        possible_face_indices = {}
        for edge in _triangle_edge_keys(current_face_verts):
            if edge not in edges_faces:
                continue
            checked_edge = {face_index: edge for face_index in edges_faces[edge]
                            if face_index != current_face_index and face_index not in done_faces_indices}
            possible_face_indices.update(checked_edge)
        for face_index, edge in possible_face_indices.items():
            if not current_strip:
                next_face_index = face_index
                break
            elif edge == tuple(current_strip[-2:]) or edge == tuple(reversed(current_strip[-2:])):
                next_face_index = face_index
                break
            elif edge == (current_strip[-1], current_strip[-2]):
                if len(current_strip) % 2 != 0:
                    # create a degenerate triangle to join them
                    current_strip.append(current_strip[-2])
                next_face_index = face_index

        if next_face_index:
            faces_indices.remove(next_face_index)
            current_face_index = next_face_index
        else:
            strips.append(current_strip)
            current_strip = []
            try:
                current_face_index = faces_indices.popleft()
            except IndexError:
                process_faces = False

    prev_strip_len = 0
    # join strips with degenerate triangles
    for strip in strips:
        if not prev_strip_len:
            joined_strips.extend(strip)
            prev_strip_len = len(strip)
        elif prev_strip_len % 2 == 0:
            joined_strips.extend((joined_strips[-1], strip[0]))
            joined_strips.extend(strip)
            prev_strip_len = len(strip)
        else:
            joined_strips.extend((joined_strips[-1], strip[0], strip[0]))
            joined_strips.extend(strip)
            prev_strip_len = len(strip)

    return joined_strips


def get_model_bounding_box(blender_objects):
    meshes = (ob.data for ob in blender_objects if ob.type == 'MESH')
    min_x = 99999999
    min_y = 99999999
    min_z = 99999999

    max_x = -99999999
    max_y = -99999999
    max_z = -99999999

    for mesh in meshes:
        for vert in mesh.vertices:
            x, y, z = vert.co[:]
            if x > max_x:
                max_x = x
            if y > max_y:
                max_y = y
            if z > max_z:
                max_z = z
            if x < min_x:
                min_x = x
            if y < min_y:
                min_y = y
            if z < min_z:
                min_z = z
    return BoundingBox(
        min_x, min_y, min_z,
        max_x, max_y, max_z
    )


def get_model_bounding_sphere(blender_objects):
    # TODO: optimize

    bbox = get_model_bounding_box(blender_objects)
    meshes = (ob.data for ob in blender_objects if ob.type == 'MESH')
    vertices = (v.co for mesh in meshes for v in mesh.vertices)

    center_x = (bbox.min_x + bbox.max_x) / 2
    center_y = (bbox.min_y + bbox.max_y) / 2
    center_z = (bbox.min_z + bbox.max_z) / 2
    center = [center_x, center_y, center_z]

    radius = max(map(lambda vertex: get_dist(center, vertex), vertices))
    return center + [radius]


def build_uvs(bl_mesh, uvs, name="uv"):
    """Add a UV layer from a flat per-vertex [u0, v0, u1, v1, ...] list."""
    if not uvs:
        return
    uv_layer = bl_mesh.uv_layers.new(name=name)
    per_loop_list = []
    for loop in bl_mesh.loops:
        offset = loop.vertex_index * 2
        per_loop_list.extend((uvs[offset], uvs[offset + 1]))
    uv_layer.data.foreach_set("uv", per_loop_list)


def get_uvs_per_loop(blender_mesh_object, layer_index):
    """
    Return {loop_index: (uv_x, uv_y)}, one entry per mesh corner (as opposed
    to per vertex): a shared vertex can be part of more than one UV island,
    so its corners can legitimately have different UVs.

    Callers ask for a fixed number of layers because that is what the vertex
    formats allow, so a mesh with fewer is the normal case, not an error.
    Asking how many there are rather than indexing and catching the failure
    keeps Blender from printing "Array iterator out of range" to stdout: it
    writes that before raising, so catching the exception does not suppress
    it, and once per missing layer per mesh it reads like a real error in
    the middle of an export log.
    """
    loops = {}
    uv_layers = blender_mesh_object.data.uv_layers
    if layer_index >= len(uv_layers):
        return loops
    uv_layer = uv_layers[layer_index]
    uvs_per_loop = uv_layer.data
    if not uvs_per_loop:
        return loops
    for i, data in enumerate(uvs_per_loop):
        loops[i] = (data.uv[0], data.uv[1])
    return loops


def get_mesh_vertex_groups(bl_mesh):
    """
    Given a mesh object, return a dict
    with `vertex_group_index : [vertices...]
    """
    vertex_groups = {}  # index: vertices

    for v in bl_mesh.data.vertices:
        v_groups = {g.group for g in v.groups}
        for v_group in v_groups:
            vertex_groups.setdefault(v_group, []).append(v)

    return vertex_groups


def get_bone_indices_and_weights_per_vertex(blender_object):
    """
    Return {vertex_index: [(bone_index, weight_value), ...]}
    """
    vertex_groups = blender_object.vertex_groups
    modifiers = {m.type: m for m in blender_object.modifiers}
    weights_per_vertex = {}
    if blender_object.type != 'MESH':
        raise TypeError('Blender object is not a mesh')
    if not vertex_groups or 'ARMATURE' not in modifiers:
        return weights_per_vertex
    armature = modifiers['ARMATURE'].object.data
    bone_names_to_index = {b.name: i for i, b in enumerate(armature.bones)}
    # https://www.blender.org/api/blender_python_api_current/bpy.types.VertexGroupElement.html
    vertex_groups = blender_object.vertex_groups
    for vertex in blender_object.data.vertices:
        for group in vertex.groups:
            weights_per_vertex.setdefault(vertex.index, [])
            if not group.weight:
                continue
            # avoiding list comprehensions for readability
            # bones in blender are matched to vertex group only by name
            vgroup_name = vertex_groups[group.group].name
            try:
                bone_index = bone_names_to_index[vgroup_name]
            except KeyError:
                raise AlbamCheckFailure(
                    "The object includes a vertex group that doesn't match any bone in the armature",
                    details=f" Object: {blender_object.name}, Vertex group: {vgroup_name}",
                    solution="Please remove or rename the vertex group to match the existing bones in"
                    " the armature")
            pair = (bone_index, group.weight)
            weights_per_vertex[vertex.index].append(pair)
    return weights_per_vertex


def get_normals_per_loop(blender_mesh):
    """Return {loop_index: normal}, one (split) normal per mesh corner."""
    normals = {}

    if blender_mesh.has_custom_normals:
        try:
            blender_mesh.calc_normals_split()
        except AttributeError:
            # blender 4.1+
            pass
        for i, loop in enumerate(blender_mesh.loops):
            normals[i] = loop.normal
    else:
        for i, loop in enumerate(blender_mesh.loops):
            normals[i] = blender_mesh.vertices[loop.vertex_index].normal
    return normals


def get_tangents_per_loop(blender_mesh):
    """Return {loop_index: tangent}, one tangent per mesh corner."""
    tangents = {}
    try:
        uv_name = blender_mesh.uv_layers[0].name
    except IndexError:
        return tangents
    try:
        blender_mesh.calc_tangents(uvmap=uv_name)
    except RuntimeError:
        print("Mesh {} has no UV".format(blender_mesh.name))
        return tangents
    for i, loop in enumerate(blender_mesh.loops):
        tangents[i] = loop.tangent
    return tangents


def get_colors_per_loop(blender_mesh):
    """
    Return {loop_index: (r, g, b, a)} for the first color attribute, if any,
    one entry per mesh corner regardless of the attribute's storage domain.
    """
    colors = {}
    try:
        color_layer = blender_mesh.color_attributes[0]
    except IndexError:
        return colors
    if color_layer.domain == 'CORNER':
        for i, item in enumerate(color_layer.data):
            colors[i] = tuple(item.color)
    else:  # 'POINT'
        for i, loop in enumerate(blender_mesh.loops):
            colors[i] = tuple(color_layer.data[loop.vertex_index].color)
    return colors


def ensure_material_nodes(bl_material):
    """Give `bl_material` a node tree, on every Blender version albam supports.

    Up to 4.5, `bpy.data.materials.new()` returns a material with `use_nodes`
    off and no `node_tree` at all, so the assignment here is what builds the
    tree the callers immediately start adding nodes to. From 5.0 on materials
    are node-based unconditionally: the tree is already there, and `use_nodes`
    only survives as a deprecated no-op that warns on both read and write
    ("'Material.use_nodes' is expected to be removed in Blender 6.0"). Testing
    `node_tree` rather than `use_nodes` is what keeps 4.2/4.5 working without
    touching the deprecated property on 5.x.
    """
    if bl_material.node_tree is None:
        bl_material.use_nodes = True


def material_uses_nodes(bl_material):
    """Whether `bl_material` renders from its node tree.

    The counterpart to `ensure_material_nodes` for reads. Before 5.0 this is
    exactly `use_nodes`, and it has to stay that way: unticking "Use Nodes" in
    the UI leaves `node_tree` populated, so a material with nodes disabled but
    a tree still hanging off it must read as not node-based. From 5.0 on the
    toggle is gone in all but name - it reads True always and warns - so the
    tree itself is the only thing left to ask about.
    """
    if bpy.app.version >= (5, 0, 0):
        return bl_material.node_tree is not None
    return bl_material.use_nodes


def group_socket_names_of(output_socket):
    """Names of the shader-group inputs a node output ends up feeding, in order.

    A texture node usually links straight into the MT Framework group, but a
    two-channel normal map goes through a small chain first (separate colour,
    scale, combine) and then reaches more than one group socket, so callers pick
    the name they recognise rather than trusting the first link.
    """
    names = []
    immediate = []
    frontier = [output_socket]
    visited = set()
    while frontier:
        socket = frontier.pop(0)
        for link in socket.links:
            node = getattr(link, "to_node", None)
            if node is None or node.bl_idname == "ShaderNodeGroup":
                # the group socket, or a link stand-in without a node behind it
                if link.to_socket.name not in names:
                    names.append(link.to_socket.name)
                continue
            if socket is output_socket:
                # a plain link, not part of a chain: report it as before
                immediate.append(link.to_socket.name)
            if id(node) in visited:
                continue
            visited.add(id(node))
            frontier.extend(node.outputs)
    return names or immediate


def get_bl_teximage_nodes(bl_materials):
    images = {}
    default = {
        "materials": {},  # <mat_name>: (material, node)
        "image": None,
        "serialized_vfile": None,
    }
    for mat in bl_materials:
        if not mat.node_tree:
            continue  # TODO: pre-check
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE":
                color_out = node.outputs['Color']
                if not group_socket_names_of(color_out):
                    continue  # not wired into a shader group
                try:
                    im_mapped = images.setdefault(node.image.name, deepcopy(default))
                except AttributeError:
                    # print(f"The node {node.name} has no image")
                    continue
                im_mapped["materials"][mat.name] = (mat, node)
                im_mapped["image"] = node.image
    return images


def get_bl_materials(blender_objects):
    """Get material data from objects
    Only counting the first material of the mesh
    """
    materials = []
    cache = set()
    meshes = [ob.data for ob in blender_objects if ob.type == 'MESH']
    for ob in meshes:
        if not ob.materials:
            continue
        mat = ob.materials[0]
        if mat and mat.name not in cache:
            materials.append(mat)
            cache.add(mat.name)
    return materials


def is_blimage_dds(bl_im):
    is_dds = False
    if bl_im.packed_file:
        data = bl_im.packed_file.data
    else:
        fp = bpy.path.abspath(bl_im.filepath)
        try:
            with open(fp, 'rb') as f:
                data = f.read(4)
        except OSError:
            # Generated images, or ones whose file was moved or deleted
            return False
    id_magic = data[:4]
    if id_magic == b"DDS ":
        is_dds = True
    return is_dds


def image_rgba_top_down(bl_image):
    """The image's pixels as 8-bit RGBA bytes, top row first.

    Blender stores rows bottom-up as floats; DDS and the block encoders want
    them top-down and 8-bit.
    """
    width, height = bl_image.size
    return _image_rgba(bl_image).reshape(height, width * 4)[::-1].tobytes()


def _image_rgba(bl_image):
    import numpy as np

    width, height = bl_image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    bl_image.pixels.foreach_get(pixels)
    return (np.clip(pixels, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def image_to_dds(bl_image, fourcc="DXT1", mipmaps=True):
    """The image encoded as a DDS: block-compressed as DXT1, DXT5, BC5 or
    BC7, or - with `fourcc` None - uncompressed A8R8G8B8. A full mip chain
    unless `mipmaps` is False; never one for an uncompressed image."""
    from bc7enc import pack_dds
    from .dds import DDSHeader

    width, height = _require_pixels(bl_image)
    if fourcc is None:
        header = DDSHeader(dwHeight=height, dwWidth=width)
        header.set_constants()
        header.set_variables(compressed=False)
        return bytes(header) + _bgra(image_rgba_top_down(bl_image))

    blocks = pack_dds(image_rgba_top_down(bl_image), width, height, fourcc, mipmaps=mipmaps)
    header = DDSHeader(
        dwHeight=height,
        dwWidth=width,
        dwMipMapCount=max(width, height).bit_length() if mipmaps else 0,
        pixelfmt_dwFourCC=fourcc.encode(),
    )
    header.set_constants()
    header.set_variables()
    return bytes(header) + blocks


def _require_pixels(bl_image):
    """The image's (width, height), refusing an image with none: one whose
    file is missing reads as 0x0 rather than failing, and would otherwise be
    written as an empty texture."""
    width, height = bl_image.size
    if not width or not height:
        raise AlbamCheckFailure(
            f"Image {bl_image.name} has no pixels to encode",
            details="Blender could not load it, so there is nothing to export",
            solution="Check the image's file path, or reload it",
        )
    return width, height


def image_to_tga(bl_image):
    """The image as an uncompressed 32-bit TGA, rows top-down (descriptor
    0x20) - how every TGA RE4UHD ships is laid out."""
    import struct

    width, height = _require_pixels(bl_image)
    # Image type 2 (uncompressed true colour), 32 bits per pixel.
    header = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, width, height, 32, 0x20)
    return header + _bgra(image_rgba_top_down(bl_image))


def _bgra(rgba):
    import numpy as np

    return np.frombuffer(rgba, dtype=np.uint8).reshape(-1, 4)[:, [2, 1, 0, 3]].tobytes()


def get_dist(point_a, point_b):
    x1, y1, z1 = point_a
    x2, y2, z2 = point_b
    x3 = x1 - x2
    y3 = y1 - y2
    z3 = z1 - z2
    magnitude = math.sqrt((x3 * x3) + (y3 * y3) + (z3 * z3))
    return magnitude


def layout_node_chains(sink, chains, x_gap=300.0, y_gap=350.0):
    """
    Place upstream node chains left-to-right into an already-positioned `sink`
    node (e.g. a Principled BSDF), each chain stacked into its own row so
    parallel inputs (e.g. Base Color, Normal, Specular) don't collide.

    New nodes have no `.location` set by Blender until something positions
    them, so a loop that does `nodes.new(...)` per texture/input without ever
    touching `.location` leaves every node stacked at the same default spot.
    This is a small hand-rolled layered layout rather than a call into some
    node-arrange operator: stock Blender has no core `bpy.ops.node.*` for it,
    and the one third-party add-on commonly cited for this (Node Wrangler)
    isn't enabled by default even though it ships bundled, and its operators
    require a live NODE_EDITOR context (area/space/pinned node tree) that
    doesn't exist in the headless `bpy`-as-pip-package environment this
    importer also has to run under (see CLAUDE.md). For graphs this shallow
    (a texture, optionally through one converter node, into a fixed sink) a
    few lines of arithmetic are simpler and more predictable than depending
    on either.

    `sink`'s own location is the anchor and is left untouched.
    `chains` is an iterable of node lists ordered from the most upstream node
    to the one feeding directly into `sink` (e.g. [texture_node,
    normal_map_node]); a chain with no intermediate nodes is just
    [texture_node].
    """
    for row, chain in enumerate(chains):
        y = sink.location.y - row * y_gap
        depth = len(chain)
        for index, node in enumerate(chain):
            distance_to_sink = depth - index
            node.location = (sink.location.x - distance_to_sink * x_gap, y)


class ShaderGroupCompat:

    def __init__(self, shader_group, compat="NEW"):
        self.shader_group = shader_group
        self.compat = compat

    def new_socket(self, name, description="", in_out='INPUT', socket_type='DEFAULT', parent=None):
        if self.compat == "NEW":
            return self.shader_group.interface.new_socket(
                name, description=description, in_out=in_out, socket_type=socket_type, parent=parent)
        elif in_out == "INPUT":
            return self.shader_group.inputs.new(socket_type, name)
        elif in_out == "OUTPUT":
            return self.shader_group.outputs.new(socket_type, name)

    @property
    def inputs(self):
        if self.compat != "NEW":
            return self.shader_group.inputs
        return {item.name: item for item in self.shader_group.interface.items_tree
                if item.item_type == "SOCKET" and item.in_out == "INPUT"}

    @property
    def outputs(self):
        if self.compat != "NEW":
            return self.shader_group.outputs
        return {item.name: item for item in self.shader_group.interface.items_tree
                if item.item_type == "SOCKET" and item.in_out == "OUTPUT"}


class BaseMaterialCustomProperties(bpy.types.PropertyGroup):
    """Copies a property group's own annotated fields to and from a parsed
    struct, with the hex-string fields a Blender UI needs converted back to
    the integers the struct holds.

    Here rather than in an engine: nothing about it is specific to a format,
    and an engine importing it from another engine would tie the two
    together for no reason.
    """

    def copy_custom_properties_to(self, dst_obj):
        for attr_name in self.__annotations__:
            if type(getattr(self, attr_name)) is str:
                setattr(dst_obj, attr_name, int(getattr(self, attr_name), 16))
            else:
                setattr(dst_obj, attr_name, getattr(self, attr_name))

    def copy_custom_properties_from(self, src_obj):
        for attr_name in self.__annotations__:
            try:
                setattr(self, attr_name, getattr(src_obj, attr_name))
            except TypeError:
                setattr(self, attr_name, hex(getattr(src_obj, attr_name)))
