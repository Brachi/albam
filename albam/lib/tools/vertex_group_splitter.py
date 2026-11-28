"""Connected mesh splitting for MTFW's 32-bone mesh palette."""

from collections import Counter, defaultdict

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


def _face_parts(mesh, face_groups, face_weights, vertex_groups, adjacency, max_groups):
    """Grow connected face regions from the most widely used remaining bone."""
    remaining = set(range(len(mesh.polygons)))
    remaining_vertex_faces = Counter(
        vertex_index
        for polygon in mesh.polygons
        for vertex_index in set(polygon.vertices)
    )
    parts = []

    def remove_face(face_index):
        remaining.remove(face_index)
        for vertex_index in set(mesh.polygons[face_index].vertices):
            remaining_vertex_faces[vertex_index] -= 1

    while remaining:
        group_coverage = Counter()
        for vertex_index, face_count in remaining_vertex_faces.items():
            if face_count:
                group_coverage.update(vertex_groups[vertex_index])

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
            seed_face = max(
                (face_index for face_index in remaining if seed_group in face_groups[face_index]),
                key=lambda face_index: (
                    face_weights[face_index].get(seed_group, 0.0),
                    len(face_groups[face_index]),
                    -face_index,
                ),
            )

        part = {seed_face}
        palette = set(face_groups[seed_face])
        remove_face(seed_face)
        frontier = set(adjacency[seed_face]) & remaining

        while True:
            fitting_frontier = [
                face_index
                for face_index in frontier
                if face_index in remaining
                and len(palette | face_groups[face_index]) <= max_groups
            ]
            if fitting_frontier:
                def score(face_index):
                    groups = face_groups[face_index]
                    existing_weight = sum(
                        weight for group, weight in face_weights[face_index].items()
                        if group in palette
                    )
                    total_weight = sum(face_weights[face_index].values())
                    affinity = existing_weight / total_weight if total_weight else 0.0
                    added_groups = groups - palette
                    added_coverage = sum(group_coverage[group] for group in added_groups)
                    return (
                        affinity,
                        -len(added_groups),
                        added_coverage,
                        -face_index,
                    )

                next_face = max(fitting_frontier, key=score)
            else:
                # Keep detached geometry together when it already uses only
                # bones in this palette. This avoids one object per island.
                compatible = [
                    face_index for face_index in remaining
                    if face_groups[face_index] <= palette
                ]
                if not compatible:
                    break
                next_face = max(
                    compatible,
                    key=lambda face_index: (
                        sum(face_weights[face_index].values()),
                        -face_index,
                    ),
                )

            part.add(next_face)
            palette.update(face_groups[next_face])
            remove_face(next_face)
            frontier.discard(next_face)
            frontier.update(adjacency[next_face] & remaining)

        parts.append(part)

    _merge_small_parts(parts, face_groups, adjacency, max_groups)
    return sorted(parts, key=lambda part: (-len(part), min(part)))


def _merge_small_parts(parts, face_groups, adjacency, max_groups):
    """Merge tiny regions into adjacent palettes when their groups still fit."""
    while True:
        part_groups = [
            set().union(*(face_groups[face_index] for face_index in part))
            for part in parts
        ]
        small_indices = sorted(
            (index for index, part in enumerate(parts) if len(part) < MIN_FACES_PER_PART),
            key=lambda index: (len(parts[index]), min(parts[index])),
        )
        merged = False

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

        for small_index in small_indices:
            merge_targets = [
                other_index
                for other_index in boundary_counts[small_index]
                if len(part_groups[small_index] | part_groups[other_index]) <= max_groups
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
            del parts[small_index]
            merged = True
            break

        if not merged:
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
    active_groups = set()

    for vertex in mesh.vertices:
        groups = {
            membership.group
            for membership in vertex.groups
            if membership.group in exportable_groups and membership.weight > WEIGHT_EPSILON
        }
        vertex_groups.append(groups)
        active_groups.update(groups)

    # A mesh already under the game limit needs no palette split. In
    # particular, do not turn every detached triangle/card into its own object.
    if len(active_groups) <= max_groups:
        return []

    if not mesh.polygons:
        raise ValueError("the mesh has weighted vertices but no faces to split")

    face_vertex_indices = set()
    face_groups = []
    face_weights = []
    for polygon in mesh.polygons:
        vertices = set(polygon.vertices)
        face_vertex_indices.update(vertices)
        groups = set()
        weights = Counter()
        for vertex_index in vertices:
            groups.update(vertex_groups[vertex_index])
            for membership in mesh.vertices[vertex_index].groups:
                if membership.group in exportable_groups and membership.weight > WEIGHT_EPSILON:
                    weights[membership.group] += membership.weight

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

        if backup_mesh.users == 0:
            bpy.data.meshes.remove(backup_mesh)
        return [source, *[
            obj for obj in created_objects if obj.type == 'MESH'
        ]]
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
