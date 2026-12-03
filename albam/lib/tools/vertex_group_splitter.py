"""Connected mesh splitting for MTFW's 32-bone mesh palette."""

from collections import Counter, defaultdict
from heapq import heapify, heappop, heappush

import bmesh
import bpy


MAX_BONE_PALETTE_SIZE = 32
MIN_FACES_PER_PART = 8
WEIGHT_EPSILON = 1e-8


def _exportable_group_indices(blender_object):
    armature = blender_object.find_armature()
    if armature is None:
        return {group.index for group in blender_object.vertex_groups}

    bone_names = {bone.name for bone in armature.pose.bones}
    return {
        group.index
        for group in blender_object.vertex_groups
        if group.name in bone_names
    }


def count_exportable_weighted_groups(blender_object):
    """Count distinct, weighted vertex groups that the MTFW exporter treats as bones."""
    exportable_groups = _exportable_group_indices(blender_object)
    return len({
        membership.group
        for vertex in blender_object.data.vertices
        for membership in vertex.groups
        if membership.group in exportable_groups and membership.weight > WEIGHT_EPSILON
    })


def _face_adjacency(mesh):
    edge_faces = defaultdict(list)
    for polygon in mesh.polygons:
        for edge_key in polygon.edge_keys:
            edge_faces[tuple(sorted(edge_key))].append(polygon.index)

    adjacency = [set() for _ in mesh.polygons]
    for linked_faces in edge_faces.values():
        for face_index in linked_faces:
            adjacency[face_index].update(
                other_index for other_index in linked_faces if other_index != face_index
            )
    return adjacency


def _face_parts(
    mesh, face_vertices, face_groups, face_weights, vertex_groups, adjacency, max_groups
):
    """Grow connected face regions from the most widely used remaining bone."""
    remaining = set(range(len(mesh.polygons)))
    remaining_vertex_faces = Counter(
        vertex_index
        for vertices in face_vertices
        for vertex_index in vertices
    )
    remaining_group_coverage = Counter()
    for vertex_index in remaining_vertex_faces:
        remaining_group_coverage.update(vertex_groups[vertex_index])

    seed_faces_by_group = defaultdict(list)
    for face_index, groups in enumerate(face_groups):
        for group in groups:
            seed_faces_by_group[group].append((
                -face_weights[face_index].get(group, 0.0),
                -len(groups),
                face_index,
            ))
    for candidates in seed_faces_by_group.values():
        heapify(candidates)

    parts = []
    fallback_palette = None
    fallback_faces = []
    face_total_weights = [sum(weights.values()) for weights in face_weights]

    def remove_face(face_index):
        remaining.remove(face_index)
        for vertex_index in face_vertices[face_index]:
            remaining_vertex_faces[vertex_index] -= 1
            if not remaining_vertex_faces[vertex_index]:
                for group in vertex_groups[vertex_index]:
                    remaining_group_coverage[group] -= 1
                    if not remaining_group_coverage[group]:
                        del remaining_group_coverage[group]

    while remaining:
        # Keep the original per-part coverage values stable while growing its
        # frontier; only the next part should see the updated vertex counts.
        group_coverage = remaining_group_coverage.copy()
        if not group_coverage:
            # Unweighted faces have no palette cost; keep them with an existing
            # part rather than creating a separate unweighted object.
            if parts:
                parts[0].update(remaining)
                remaining.clear()
                break
            seed_face = min(remaining)
        else:
            seed_group = max(group_coverage, key=lambda group: (group_coverage[group], -group))
            seed_candidates = seed_faces_by_group[seed_group]
            while seed_candidates and seed_candidates[0][2] not in remaining:
                heappop(seed_candidates)
            seed_face = seed_candidates[0][2]

        part = {seed_face}
        palette = set(face_groups[seed_face])
        remove_face(seed_face)
        frontier = set(adjacency[seed_face]) & remaining
        frontier_candidates = []

        def candidate_entry(face_index):
            groups = face_groups[face_index]
            existing_weight = sum(
                weight for group, weight in face_weights[face_index].items()
                if group in palette
            )
            total_weight = face_total_weights[face_index]
            affinity = existing_weight / total_weight if total_weight else 0.0
            added_groups = groups - palette
            added_coverage = sum(group_coverage[group] for group in added_groups)
            return (-affinity, len(added_groups), -added_coverage, face_index)

        frontier_candidates = [
            candidate_entry(face_index)
            for face_index in frontier
            if len(palette | face_groups[face_index]) <= max_groups
        ]
        heapify(frontier_candidates)

        while True:
            while frontier_candidates and frontier_candidates[0][-1] not in remaining:
                heappop(frontier_candidates)

            if frontier_candidates:
                next_face = heappop(frontier_candidates)[-1]
            else:
                # Keep detached geometry together when it already uses only
                # bones in this palette. This avoids one object per island.
                palette_key = frozenset(palette)
                if palette_key != fallback_palette:
                    fallback_palette = palette_key
                    fallback_faces = [
                        (-face_total_weights[face_index], face_index)
                        for face_index in remaining
                        if face_groups[face_index] <= palette
                    ]
                    heapify(fallback_faces)
                while fallback_faces and fallback_faces[0][1] not in remaining:
                    heappop(fallback_faces)
                if not fallback_faces:
                    break
                _, next_face = heappop(fallback_faces)

            part.add(next_face)
            previous_palette_size = len(palette)
            palette.update(face_groups[next_face])
            remove_face(next_face)
            frontier.discard(next_face)
            if len(palette) != previous_palette_size:
                frontier_candidates = [
                    candidate_entry(face_index)
                    for face_index in frontier
                    if face_index in remaining
                    and len(palette | face_groups[face_index]) <= max_groups
                ]
                heapify(frontier_candidates)

            for neighbor_index in adjacency[next_face]:
                if neighbor_index in remaining and neighbor_index not in frontier:
                    frontier.add(neighbor_index)
                    if len(palette | face_groups[neighbor_index]) <= max_groups:
                        heappush(frontier_candidates, candidate_entry(neighbor_index))

        parts.append(part)

    _merge_small_parts(parts, face_groups, adjacency, max_groups)
    return sorted(parts, key=lambda part: (-len(part), min(part)))


def _merge_small_parts(parts, face_groups, adjacency, max_groups):
    """Merge tiny regions into adjacent palettes when their groups still fit."""
    active_parts = set(range(len(parts)))
    part_groups = [
        set().union(*(face_groups[face_index] for face_index in part))
        for part in parts
    ]
    face_owner = {
        face_index: part_index
        for part_index, part in enumerate(parts)
        for face_index in part
    }
    boundary_counts = [Counter() for _ in parts]
    for face_index, neighbors in enumerate(adjacency):
        part_index = face_owner.get(face_index)
        for neighbor in neighbors:
            neighbor_part = face_owner.get(neighbor)
            if part_index is not None and neighbor_part is not None and part_index != neighbor_part:
                boundary_counts[part_index][neighbor_part] += 1

    while True:
        small_indices = sorted(
            (
                index for index in active_parts
                if len(parts[index]) < MIN_FACES_PER_PART
            ),
            key=lambda index: (len(parts[index]), min(parts[index])),
        )
        merged = False

        for small_index in small_indices:
            merge_targets = [
                other_index
                for other_index in boundary_counts[small_index]
                if other_index in active_parts and
                len(part_groups[small_index] | part_groups[other_index]) <= max_groups
            ]
            if not merge_targets:
                continue

            target_index = max(
                merge_targets,
                key=lambda index: (
                    boundary_counts[small_index][index],
                    -len(part_groups[small_index] | part_groups[index]),
                    len(parts[index]),
                ),
            )
            parts[target_index].update(parts[small_index])
            part_groups[target_index].update(part_groups[small_index])
            for neighbor_index, boundary_count in tuple(boundary_counts[small_index].items()):
                if neighbor_index == target_index:
                    continue
                boundary_counts[neighbor_index].pop(small_index, None)
                boundary_counts[neighbor_index][target_index] += boundary_count
                boundary_counts[target_index][neighbor_index] += boundary_count
            boundary_counts[target_index].pop(small_index, None)
            boundary_counts[small_index].clear()
            active_parts.remove(small_index)
            merged = True
            break

        if not merged:
            parts[:] = [part for index, part in enumerate(parts) if index in active_parts]
            return


def plan_vertex_group_split(blender_object, max_groups=MAX_BONE_PALETTE_SIZE):
    """Return connected polygon-index sets, each using at most `max_groups` bones.

    An empty list means the mesh is already within the palette limit. The
    planner preserves every original weight
    by assigning each complete polygon to a palette containing all of its
    weighted, exportable groups.
    """
    if blender_object.type != 'MESH':
        raise ValueError(f"{blender_object.name!r} is not a mesh")

    mesh = blender_object.data
    exportable_groups = _exportable_group_indices(blender_object)
    vertex_groups = []
    vertex_weights = []
    active_groups = set()

    for vertex in mesh.vertices:
        weights = {
            membership.group: membership.weight
            for membership in vertex.groups
            if membership.group in exportable_groups and membership.weight > WEIGHT_EPSILON
        }
        groups = set(weights)
        vertex_groups.append(groups)
        vertex_weights.append(weights)
        active_groups.update(groups)

    # A mesh already under the game limit needs no palette split. In
    # particular, do not turn every detached triangle/card into its own object.
    if len(active_groups) <= max_groups:
        return []

    if not mesh.polygons:
        raise ValueError("the mesh has weighted vertices but no faces to split")

    face_vertex_indices = set()
    face_vertices = [tuple(polygon.vertices) for polygon in mesh.polygons]
    face_groups = []
    face_weights = []
    for polygon, vertices in zip(mesh.polygons, face_vertices):
        face_vertex_indices.update(vertices)
        groups = set()
        weights = Counter()
        for vertex_index in vertices:
            groups.update(vertex_groups[vertex_index])
            weights.update(vertex_weights[vertex_index])

        if len(groups) > max_groups:
            raise ValueError(
                f"face {polygon.index} alone uses {len(groups)} weighted bone groups; "
                f"triangulate that face before splitting"
            )
        face_groups.append(groups)
        face_weights.append(weights)

    weighted_loose_vertices = [
        vertex.index
        for vertex in mesh.vertices
        if vertex.index not in face_vertex_indices and vertex_groups[vertex.index]
    ]
    adjacency = _face_adjacency(mesh)
    parts = _face_parts(
        mesh,
        face_vertices,
        face_groups,
        face_weights,
        vertex_groups,
        adjacency,
        max_groups,
    )
    if weighted_loose_vertices and (len(active_groups) > max_groups or len(parts) > 1):
        raise ValueError(
            "the mesh has weighted vertices outside faces; attach them to faces or remove them first"
        )
    if len(parts) <= 1:
        return []

    if any(
        len(set().union(*(face_groups[face_index] for face_index in part))) > max_groups
        for part in parts
    ):
        raise RuntimeError("internal error: a generated part exceeds the bone palette limit")
    return parts


def _select_object(context, blender_object):
    bpy.ops.object.select_all(action='DESELECT')
    blender_object.select_set(True)
    context.view_layer.objects.active = blender_object


def _unique_attribute_name(mesh, base_name):
    name = base_name
    suffix = 1
    while mesh.attributes.get(name) is not None:
        name = f"{base_name}_{suffix}"
        suffix += 1
    return name


def _add_int_attribute(mesh, base_name, domain, values):
    name = _unique_attribute_name(mesh, base_name)
    attribute = mesh.attributes.new(name=name, type='INT', domain=domain)
    attribute.data.foreach_set("value", values)
    return name


def _separate_selected_faces(context, blender_object, face_indices, created_objects):
    _select_object(context, blender_object)
    bpy.ops.object.mode_set(mode='EDIT')

    edit_mesh = bmesh.from_edit_mesh(blender_object.data)
    edit_mesh.faces.ensure_lookup_table()
    edit_mesh.faces.index_update()
    for vertex in edit_mesh.verts:
        vertex.select_set(False)
    for edge in edit_mesh.edges:
        edge.select_set(False)
    for face in edit_mesh.faces:
        face.select_set(False)
    for face_index in face_indices:
        edit_mesh.faces[face_index].select_set(True)
    bmesh.update_edit_mesh(blender_object.data, loop_triangles=False, destructive=False)

    before = {obj.as_pointer() for obj in bpy.data.objects}
    result = bpy.ops.mesh.separate(type='SELECTED')
    bpy.ops.object.mode_set(mode='OBJECT')
    new_objects = [obj for obj in bpy.data.objects if obj.as_pointer() not in before]
    created_objects.extend(new_objects)
    if 'FINISHED' not in result or len(new_objects) != 1:
        raise RuntimeError("Blender could not separate the selected faces")
    return new_objects[0]


def _remove_object_and_mesh(blender_object):
    mesh = blender_object.data if blender_object.type == 'MESH' else None
    bpy.data.objects.remove(blender_object, do_unlink=True)
    if mesh is not None and mesh.users == 0:
        bpy.data.meshes.remove(mesh)


def _duplicate_mesh_object(context, source, suffix):
    duplicate = source.copy()
    duplicate.data = source.data.copy()
    duplicate.name = f"{source.name}_{suffix}"
    duplicate.data.name = duplicate.name
    collections = tuple(source.users_collection)
    if collections:
        for collection in collections:
            collection.objects.link(duplicate)
    else:
        context.collection.objects.link(duplicate)
    return duplicate


def _remove_zero_weight_vertex_groups(blender_object):
    unused_group_indices = {group.index for group in blender_object.vertex_groups}
    for vertex in blender_object.data.vertices:
        unused_group_indices.difference_update(
            membership.group
            for membership in vertex.groups
            if membership.weight > 0.0
        )

    for group_index in sorted(unused_group_indices, reverse=True):
        blender_object.vertex_groups.remove(blender_object.vertex_groups[group_index])


def _capture_corner_normals(mesh):
    mesh.update()
    corner_normals = mesh.corner_normals
    if len(corner_normals) != len(mesh.loops):
        raise RuntimeError("Blender could not calculate the mesh corner normals")
    return [tuple(normal.vector) for normal in corner_normals]


def _tag_original_loops(mesh):
    return _add_int_attribute(
        mesh,
        ".albam_split_original_loop",
        'CORNER',
        list(range(len(mesh.loops))),
    )


def _restore_corner_normals(mesh, original_normals, loop_index_attribute_name):
    attribute = mesh.attributes.get(loop_index_attribute_name)
    if attribute is None or len(attribute.data) != len(mesh.loops):
        raise RuntimeError("Blender did not preserve the temporary loop mapping while splitting")

    original_loop_indices = [item.value for item in attribute.data]
    if any(index < 0 or index >= len(original_normals) for index in original_loop_indices):
        raise RuntimeError("Blender produced an invalid loop mapping while splitting")

    mesh.normals_split_custom_set([
        original_normals[index] for index in original_loop_indices
    ])
    mesh.attributes.remove(attribute)
    mesh.update()


def split_mesh_object(context, source, face_parts):
    """Separate planned face parts while retaining Blender's mesh attributes."""
    original_mesh = source.data
    backup_mesh = original_mesh.copy()
    created_objects = []
    working_mesh = original_mesh

    try:
        # Editing a shared mesh would also split every unselected object that
        # uses the same datablock. Give this object its own copy first.
        if original_mesh.users > 1:
            source.data = original_mesh.copy()
            working_mesh = source.data

        original_corner_normals = _capture_corner_normals(working_mesh)
        loop_index_attribute_name = _tag_original_loops(working_mesh)
        total_faces = len(working_mesh.polygons)
        main_part = face_parts[0]

        for part_number, face_part in enumerate(face_parts[1:], start=2):
            temporary = _duplicate_mesh_object(context, source, f"split_work_{part_number:02d}")
            created_objects.append(temporary)
            piece = _separate_selected_faces(context, temporary, face_part, created_objects)
            _remove_object_and_mesh(temporary)
            created_objects.remove(temporary)
            piece.name = f"{source.name}_part_{part_number:02d}"
            piece.data.name = piece.name

        complement = set(range(total_faces)) - main_part
        if complement:
            remainder = _separate_selected_faces(context, source, complement, created_objects)
            _remove_object_and_mesh(remainder)
            created_objects.remove(remainder)

        split_objects = [source, *[
            obj for obj in created_objects if obj.type == 'MESH'
        ]]
        for blender_object in split_objects:
            _restore_corner_normals(
                blender_object.data,
                original_corner_normals,
                loop_index_attribute_name,
            )
            _remove_zero_weight_vertex_groups(blender_object)

        if backup_mesh.users == 0:
            bpy.data.meshes.remove(backup_mesh)
        return split_objects
    except Exception:
        # Keep a failed split from leaving a half-built collection behind.
        if context.mode != 'OBJECT':
            try:
                bpy.ops.object.mode_set(mode='OBJECT')
            except RuntimeError:
                pass
        for blender_object in reversed(created_objects):
            if bpy.data.objects.get(blender_object.name) == blender_object:
                _remove_object_and_mesh(blender_object)
        if source.data != backup_mesh:
            failed_mesh = source.data
            source.data = backup_mesh
            if failed_mesh.users == 0:
                bpy.data.meshes.remove(failed_mesh)
        elif backup_mesh.users == 0:
            bpy.data.meshes.remove(backup_mesh)
        raise
