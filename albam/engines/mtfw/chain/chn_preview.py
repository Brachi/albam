"""Build CCL-style child mesh previews for CHN joints stored on pose bones."""

import bpy
from math import cos, pi, sin
from mathutils import Vector

from ..bone import get_anim_retarget
from ....lib.viewport_highlight import set_active_preview_highlight
from .ccl_preview import _append_capsule, _append_sphere
from .graph import ordered_links_from_strands
from .properties import (
    get_ccl_bone_properties,
    get_chn_file_properties,
    get_chn_joint_preview_properties,
)


CHN_MATERIAL_NAME = "Albam CHN Collision"
CHN_COLOR = (0.0, 0.49, 0.55, 1.0)
CHN_ANGLE_COLORS = (
    (0.95, 0.12, 0.10, 1.0),  # X
    (0.14, 0.82, 0.20, 1.0),  # Y
    (0.12, 0.35, 1.0, 1.0),  # Z
)
CHN_ANGLE_AXES = ("X", "Y", "Z")
CHN_STRAND_COLORS = (
    (1.0, 0.32, 0.0, 1.0),   # orange
    (1.0, 0.02, 0.85, 1.0),  # magenta
    (1.0, 0.88, 0.0, 1.0),   # yellow
)
CHN_SPHERE_SEGMENTS = 8
CHN_SPHERE_RINGS = 4
CHN_CAPSULE_HEMISPHERE_STEPS = 3


def _joint_preview_name(record, anim_id):
    return f"CHN_{anim_id:03d}_C{record.chain_index:03d}_J{record.joint_index:03d}"


def _angle_preview_name(record, anim_id, axis):
    return f"{_joint_preview_name(record, anim_id)}_ANGLE_{axis}"


def _bone_world_matrix(armature, pose_bone):
    rest_bone = armature.data.bones.get(pose_bone.name)
    if rest_bone is None:
        return None
    return armature.matrix_world @ rest_bone.matrix_local


def _record_anim_id(record, pose_bone):
    raw_id = get_anim_retarget(pose_bone, "re5") if pose_bone is not None else None
    try:
        return int(raw_id.split("_", 1)[0]) if raw_id else record.ref_joint_no
    except ValueError:
        return record.ref_joint_no


def _links_for_chain(chain_props, records):
    id_remap = {
        (record.source_ref_joint_no
         if record.source_ref_joint_no >= 0 else record.ref_joint_no):
        _record_anim_id(record, pose_bone)
        for record, pose_bone in records
    }
    if chain_props.topology_dirty:
        strands = [
            {"joints": [id_remap.get(joint.anim_id, joint.anim_id)
                        for joint in strand.joints],
             "closed": strand.closed}
            for strand in chain_props.strands
        ]
        raw_links = {}
        for record, pose_bone in records:
            try:
                slots = bytes.fromhex(record.raw_node_slots)
            except ValueError:
                slots = b""
            if len(slots) == 8 and 0 <= record.raw_node_num <= 8:
                raw_links[_record_anim_id(record, pose_bone)] = {
                    id_remap.get(target, target)
                    for target in slots[:record.raw_node_num]
                }
        return ordered_links_from_strands(strands, raw_links)

    links = {}
    has_raw = bool(records) and all(record.raw_node_num >= 0 for record, _bone in records)
    if has_raw:
        for record, pose_bone in records:
            anim_id = _record_anim_id(record, pose_bone)
            try:
                slots = bytes.fromhex(record.raw_node_slots)
            except ValueError:
                slots = b""
            if len(slots) == 8 and 0 <= record.raw_node_num <= 8:
                links[anim_id] = {
                    id_remap.get(target, target)
                    for target in slots[:record.raw_node_num]
                }
            else:
                links[anim_id] = set()
        return links

    # Backward compatibility for scenes saved before raw node slots existed.
    ordered = sorted(records, key=lambda pair: pair[0].joint_index)
    for index, (record, pose_bone) in enumerate(ordered):
        neighbors = set()
        if index:
            neighbors.add(_record_anim_id(*ordered[index - 1]))
        if index + 1 < len(ordered):
            neighbors.add(_record_anim_id(*ordered[index + 1]))
        links[_record_anim_id(record, pose_bone)] = neighbors
    return links


def _collision_material():
    material = bpy.data.materials.get(CHN_MATERIAL_NAME)
    if material is None:
        material = bpy.data.materials.new(CHN_MATERIAL_NAME)
    material.diffuse_color = CHN_COLOR
    return material


def _angle_material(axis_index):
    name = f"Albam CHN Angle {CHN_ANGLE_AXES[axis_index]}"
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material.diffuse_color = CHN_ANGLE_COLORS[axis_index]
    return material


def _strand_material(color_index):
    color = CHN_STRAND_COLORS[color_index % len(CHN_STRAND_COLORS)]
    name = f"Albam CHN Strand {color_index % len(CHN_STRAND_COLORS) + 1}"
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material.diffuse_color = color
    return material


def _remove_previews(root_object, file_props):
    _remove_legacy_highlight_overlays(root_object)
    pose_bones = file_props.armature.pose.bones if file_props.armature else ()
    for pose_bone in pose_bones:
        for record in get_ccl_bone_properties(pose_bone).chn_joints:
            record.preview_object = None
    for record in file_props.orphans:
        record.preview_object = None
    for child in tuple(root_object.children):
        if not (child.get("_albam_chn_joint_preview", False) or
                child.get("_albam_chn_angle_preview", False) or
                child.get("_albam_chn_strand_preview", False)):
            continue
        old_data_type = child.type
        old_data = child.data if old_data_type in {"MESH", "CURVE"} else None
        bpy.data.objects.remove(child, do_unlink=True)
        if old_data and old_data.users == 0:
            if old_data_type == "MESH":
                bpy.data.meshes.remove(old_data)
            else:
                bpy.data.curves.remove(old_data)


def _remove_legacy_highlight_overlays(root_object):
    """Remove bevel overlays created by earlier CHN preview versions."""
    for child in tuple(root_object.children):
        if not child.get("_albam_preview_highlight_overlay", False):
            continue
        curve = child.data if child.type == "CURVE" else None
        bpy.data.objects.remove(child, do_unlink=True)
        if curve is not None and curve.users == 0:
            bpy.data.curves.remove(curve)


def _new_preview(root_object, armature, record, pose_bone, anim_id,
                 vertices, faces, material, origin, show_collision_primitives):
    name = _joint_preview_name(record, anim_id)
    mesh = bpy.data.meshes.new(name)
    local_vertices = [tuple(Vector(vertex) - origin) for vertex in vertices]
    mesh.from_pydata(local_vertices, [], faces)
    mesh.materials.append(material)
    mesh.update()

    preview = bpy.data.objects.new(name, mesh)
    preview.parent = root_object
    preview.matrix_parent_inverse = root_object.matrix_world.inverted_safe()
    preview.show_in_front = True
    preview.display_type = "WIRE"
    preview.color = CHN_COLOR
    preview.hide_select = True
    preview.hide_render = True
    preview.hide_viewport = not show_collision_primitives
    preview["_albam_chn_joint_preview"] = True
    # Keep the generated primitive self-describing in Blender's Custom
    # Properties panel, like CCL preview objects. The editable CHN record
    # remains on its pose bone; these object properties are display metadata.
    preview["albam_chn_bone_name"] = pose_bone.name
    preview["albam_chn_anim_id"] = anim_id
    preview["albam_chn_chain_index"] = record.chain_index
    preview["albam_chn_joint_index"] = record.joint_index
    preview["albam_chn_shape"] = record.col_shape.title()
    for collection in root_object.users_collection:
        collection.objects.link(preview)

    copy_location = preview.constraints.new(type="COPY_LOCATION")
    copy_location.target = armature
    copy_location.subtarget = pose_bone.name
    copy_location.target_space = "WORLD"
    copy_location.owner_space = "WORLD"

    preview_props = get_chn_joint_preview_properties(preview)
    preview_props.armature = armature
    preview_props.reference_bone_name = pose_bone.name
    preview_props.anim_id = anim_id
    preview_props.chain_index = record.chain_index
    preview_props.joint_index = record.joint_index
    preview_props.shape = record.col_shape
    record.preview_object = preview


def _new_angle_preview(root_object, armature, record, pose_bone, anim_id,
                       axis_index, vertices, edges, origin):
    axis = CHN_ANGLE_AXES[axis_index]
    name = _angle_preview_name(record, anim_id, axis)
    mesh = bpy.data.meshes.new(name)
    local_vertices = [tuple(Vector(vertex) - origin) for vertex in vertices]
    mesh.from_pydata(local_vertices, edges, [])
    mesh.materials.append(_angle_material(axis_index))
    mesh.update()

    preview = bpy.data.objects.new(name, mesh)
    preview.parent = root_object
    preview.matrix_parent_inverse = root_object.matrix_world.inverted_safe()
    preview.show_in_front = True
    preview.display_type = "WIRE"
    preview.color = CHN_ANGLE_COLORS[axis_index]
    preview.hide_select = True
    preview.hide_render = True
    preview["_albam_chn_angle_preview"] = True
    preview["albam_chn_bone_name"] = pose_bone.name
    for collection in root_object.users_collection:
        collection.objects.link(preview)

    copy_location = preview.constraints.new(type="COPY_LOCATION")
    copy_location.target = armature
    copy_location.subtarget = pose_bone.name
    copy_location.target_space = "WORLD"
    copy_location.owner_space = "WORLD"


def _new_strand_preview(root_object, chain_index, strand_index,
                        vertices, edges):
    color_index = chain_index + strand_index
    name = f"CHN_C{chain_index:03d}_S{strand_index:03d}_LINKS"
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(vertex) for vertex in vertices], edges, [])
    mesh.materials.append(_strand_material(color_index))
    mesh.update()

    preview = bpy.data.objects.new(name, mesh)
    preview.parent = root_object
    preview.matrix_parent_inverse = root_object.matrix_world.inverted_safe()
    preview.show_in_front = True
    preview.display_type = "WIRE"
    preview.color = CHN_STRAND_COLORS[color_index % len(CHN_STRAND_COLORS)]
    preview.hide_select = True
    preview.hide_render = True
    preview["_albam_chn_strand_preview"] = True
    preview["albam_chn_chain_index"] = chain_index
    preview["albam_chn_strand_index"] = strand_index
    for collection in root_object.users_collection:
        collection.objects.link(preview)


def _append_directed_edge(vertices, edges, start, end):
    direction = end - start
    length = direction.length
    if length <= 1e-8:
        return
    direction /= length
    arrow_length = length * 0.22
    reference = (Vector((0.0, 0.0, 1.0)) if abs(direction.z) < 0.9
                 else Vector((0.0, 1.0, 0.0)))
    side = direction.cross(reference).normalized() * arrow_length * 0.55

    start_index = len(vertices)
    vertices.extend((start.copy(), end.copy()))
    edges.append((start_index, start_index + 1))

    left = end - direction * arrow_length + side
    right = end - direction * arrow_length - side
    vertices.extend((left, right))
    edges.extend((
        (start_index + 1, start_index + 2),
        (start_index + 1, start_index + 3),
        (start_index + 2, start_index + 3),
    ))


def _rebuild_strand_previews(root_object, armature, file_props,
                             record_map, records_by_chain):
    for chain in file_props.chains:
        records = records_by_chain.get(chain.chain_index, ())
        id_remap = _strand_id_remap(records)

        for strand_index, strand in enumerate(chain.strands):
            sequence = []
            for strand_joint in strand.joints:
                anim_id = id_remap.get(strand_joint.anim_id, strand_joint.anim_id)
                pair = record_map.get((chain.chain_index, anim_id))
                pose_bone = pair[1] if pair else None
                matrix = (_bone_world_matrix(armature, pose_bone)
                          if pose_bone is not None else None)
                sequence.append(
                    matrix.translation.copy() if matrix is not None else None)

            vertices = []
            edges = []
            for start, end in zip(sequence, sequence[1:]):
                if start is not None and end is not None:
                    _append_directed_edge(vertices, edges, start, end)
            if strand.closed and len(sequence) > 2:
                start, end = sequence[-1], sequence[0]
                if start is not None and end is not None:
                    _append_directed_edge(vertices, edges, start, end)

            if edges:
                _new_strand_preview(
                    root_object, chain.chain_index, strand_index,
                    vertices, edges)


def _angle_arc_geometry(matrix, origin, axis_index, minimum, maximum, radius):
    """Build a colored line arc in the reference bone's local axis plane."""
    local_axes = (
        Vector((1.0, 0.0, 0.0)),
        Vector((0.0, 1.0, 0.0)),
        Vector((0.0, 0.0, 1.0)),
    )
    basis = matrix.to_3x3()
    axis = (basis @ local_axes[axis_index]).normalized()
    first = basis @ local_axes[(axis_index + 1) % 3]
    first = (first - axis * first.dot(axis)).normalized()
    second = axis.cross(first).normalized()

    sweep = maximum - minimum
    segments = max(1, min(128, int(abs(sweep) / (pi / 24.0)) + 1))
    vertices = []
    edges = []

    def point(angle, point_radius=radius):
        return origin + point_radius * (first * cos(angle) + second * sin(angle))

    for index in range(segments + 1):
        angle = minimum + sweep * index / segments
        vertices.append(point(angle))
        if index:
            edges.append((index - 1, index))

    # Endpoint ticks also make a zero-width range visible.
    for angle in (minimum, maximum):
        start = len(vertices)
        vertices.extend((point(angle, radius * 0.88), point(angle, radius * 1.12)))
        edges.append((start, start + 1))

    return vertices, edges


def _strand_id_remap(records):
    """Map stored strand IDs to the current IDs used by CHN preview records."""
    id_remap = {}
    for record, pose_bone in records:
        anim_id = _record_anim_id(record, pose_bone)
        id_remap[record.ref_joint_no] = anim_id
        if record.source_ref_joint_no >= 0:
            id_remap[record.source_ref_joint_no] = anim_id
    return id_remap


def _use_object_wire_colors():
    """Make per-object preview colors visible in this screen's 3D Views."""
    screen = bpy.context.screen
    if screen is None:
        return
    for area in screen.areas:
        if area.type == "VIEW_3D":
            shading = area.spaces.active.shading
            if shading.wireframe_color_type != "OBJECT":
                shading.wireframe_color_type = "OBJECT"


def rebuild_chn_previews(root_object):
    if root_object is None or root_object.type != "EMPTY":
        return
    file_props = get_chn_file_properties(root_object)
    armature = file_props.armature
    _remove_previews(root_object, file_props)
    if armature is None or armature.type != "ARMATURE":
        return
    _use_object_wire_colors()

    record_map = {}
    mapped_records = []
    records_by_chain = {}
    for pose_bone in armature.pose.bones:
        for record in get_ccl_bone_properties(pose_bone).chn_joints:
            anim_id = _record_anim_id(record, pose_bone)
            record_map.setdefault((record.chain_index, anim_id), (record, pose_bone))
            records_by_chain.setdefault(record.chain_index, []).append((record, pose_bone))
            mapped_records.append((record, pose_bone))
    for record in file_props.orphans:
        record_map.setdefault((record.chain_index, record.ref_joint_no), (record, None))
        records_by_chain.setdefault(record.chain_index, []).append((record, None))

    chain_props_by_index = {chain.chain_index: chain for chain in file_props.chains}
    links_by_chain = {
        chain_index: _links_for_chain(chain_props_by_index[chain_index], records)
        for chain_index, records in records_by_chain.items()
        if chain_index in chain_props_by_index
    }

    material = _collision_material()
    show_collision_primitives = file_props.show_collision_primitives
    show_angle_limits = file_props.show_angle_limits
    for record, reference_bone in mapped_records:
        matrix = _bone_world_matrix(armature, reference_bone)
        if matrix is None:
            continue
        raw_anim_id = get_anim_retarget(reference_bone, "re5")
        try:
            anim_id = int(raw_anim_id.split("_", 1)[0]) if raw_anim_id else record.ref_joint_no
        except ValueError:
            anim_id = record.ref_joint_no
        center = matrix.translation.copy()
        world_scale = max(abs(value) for value in matrix.to_scale())
        radius = max(0.0, record.col_radius) * 0.01 * world_scale
        vertices = []
        faces = []
        face_materials = []
        if record.col_shape == "SPHERE":
            _append_sphere(
                vertices, faces, face_materials, center, radius, 0,
                segments=CHN_SPHERE_SEGMENTS, rings=CHN_SPHERE_RINGS)
        elif record.col_shape == "CAPSULE":
            links = links_by_chain.get(record.chain_index, {})
            neighbor_ids = links.get(anim_id, set())
            endpoints = []
            for neighbor_id in sorted(neighbor_ids):
                neighbor = record_map.get((record.chain_index, neighbor_id))
                next_bone = neighbor[1] if neighbor else None
                next_matrix = _bone_world_matrix(armature, next_bone) if next_bone else None
                if next_matrix is not None:
                    endpoints.append(next_matrix.translation.copy())
            if not endpoints:
                _append_sphere(
                    vertices, faces, face_materials, center, radius, 0,
                    segments=CHN_SPHERE_SEGMENTS, rings=CHN_SPHERE_RINGS)
            else:
                for endpoint in endpoints:
                    _append_capsule(vertices, faces, face_materials,
                                    center, endpoint, radius, 0,
                                    segments=CHN_SPHERE_SEGMENTS,
                                    hemisphere_steps=CHN_CAPSULE_HEMISPHERE_STEPS,
                                    sphere_rings=CHN_SPHERE_RINGS)
        _new_preview(root_object, armature, record, reference_bone, anim_id,
                     vertices, faces, material, center,
                     show_collision_primitives)
        if show_angle_limits:
            rest_bone = armature.data.bones.get(reference_bone.name)
            angle_radius = max(0.03 * world_scale,
                               (rest_bone.length if rest_bone else 0.0) *
                               world_scale * 0.18,
                               radius * 1.25)
            for axis_index, (minimum, maximum) in enumerate(
                    zip(record.min_angle, record.max_angle)):
                arc_vertices, arc_edges = _angle_arc_geometry(
                    matrix, center, axis_index, minimum, maximum,
                    angle_radius * (1.0 + 0.06 * axis_index))
                _new_angle_preview(
                    root_object, armature, record, reference_bone, anim_id,
                    axis_index, arc_vertices, arc_edges, center)
    if file_props.show_strand_links:
        _rebuild_strand_previews(
            root_object, armature, file_props, record_map, records_by_chain)
    view_layer = getattr(bpy.context, "view_layer", None)
    active_object = view_layer.objects.active if view_layer is not None else None
    update_chn_strand_highlight(root_object, active_object)
    update_chn_angle_visibility(root_object, active_object)


def update_chn_angle_visibility(root_object, active_object):
    """In Pose Mode, show angle arcs only for the active pose bone."""
    file_props = get_chn_file_properties(root_object)
    armature = file_props.armature
    pose_mode = (
        armature is not None and armature == active_object and
        armature.type == "ARMATURE" and armature.mode == "POSE"
    )
    active_bone = armature.data.bones.active if pose_mode else None
    active_bone_name = active_bone.name if active_bone is not None else None

    for child in root_object.children:
        if not child.get("_albam_chn_angle_preview", False):
            continue
        bone_name = child.get("albam_chn_bone_name")
        if bone_name is None:
            # Older .blend files may contain previews created before the bone
            # name was stored directly on each angle object.
            bone_name = next((constraint.subtarget for constraint in child.constraints
                              if constraint.type == "COPY_LOCATION"), None)
        hidden = pose_mode and bone_name != active_bone_name
        if child.hide_viewport != hidden:
            child.hide_viewport = hidden


def update_chn_strand_highlight(root_object, active_object):
    """Highlight collision previews belonging to the selected strand."""
    _remove_legacy_highlight_overlays(root_object)
    file_props = get_chn_file_properties(root_object)
    joint_previews = tuple(
        child for child in root_object.children
        if child.get("_albam_chn_joint_preview", False)
    )
    selected_previews = ()
    if (active_object == root_object and file_props.show_collision_primitives and
            0 <= file_props.active_chain_index < len(file_props.chains)):
        chain = file_props.chains[file_props.active_chain_index]
        strand_index = chain.active_strand_index
        if 0 <= strand_index < len(chain.strands):
            records = []
            armature = file_props.armature
            if armature is not None and armature.type == "ARMATURE":
                for pose_bone in armature.pose.bones:
                    records.extend(
                        (record, pose_bone)
                        for record in get_ccl_bone_properties(pose_bone).chn_joints
                        if record.chain_index == chain.chain_index
                    )
            records.extend(
                (record, None) for record in file_props.orphans
                if record.chain_index == chain.chain_index
            )
            id_remap = _strand_id_remap(records)
            selected_ids = {
                id_remap.get(joint.anim_id, joint.anim_id)
                for joint in chain.strands[strand_index].joints
            }
            selected_previews = tuple(
                preview for preview in joint_previews
                if (preview.albam_chn_joint_preview.chain_index == chain.chain_index and
                    preview.albam_chn_joint_preview.anim_id in selected_ids)
            )
    set_active_preview_highlight(joint_previews, active_objects=selected_previews)
