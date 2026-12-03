"""From a character's cutscene skeleton to her gameplay one.

Ashley's cutscene model is her own six parts, better than the gameplay
model and rigged to other skeletons: the body's has the same bone ids but
another rest pose for the fingers (and Pop Star's skirt), the face numbers
its bones its own way. An edit made on the cutscene model reaches the
gameplay model through a bone map - each cutscene bone stands for one
gameplay bone - so the weights the modder painted are renumbered, never
re-transferred, and each vertex is moved by the difference between the two
rest poses of the bones holding it (RE4 bones carry no rest rotation).

Matching, in order, for each cutscene bone:
1. the same id at the same place (within SAME_POSITION);
2. the same id somewhere else but within REPOSE_LIMIT - one bone in two rest
   poses, its parent included (nine of Ashley's finger bones hang from
   another parent in gameplay); a face numbering its bones another way puts
   a same-numbered bone hundreds of units away;
3. the gameplay bone nearest to it, within NEAR;
4. otherwise what its parent maps to, listed in `unmatched` (and, for a
   bone with no mapped ancestor, the nearest gameplay bone however far).
"""
import math
from dataclasses import dataclass, field

SAME_POSITION = 0.5
REPOSE_LIMIT = 50.0
NEAR = 3.0
ZERO = (0.0, 0.0, 0.0)


def _parse(bin_bytes):
    from .structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    return parsed


def _table(bin_bytes):
    """{bone id: (parent, (x, y, z) relative to it)}; the first entry of a
    repeated id wins, as everywhere else albam reads a bone table."""
    table = {}
    for bone in _parse(bin_bytes).bones:
        table.setdefault(bone.bone_id, (bone.parent, (bone.x, bone.y, bone.z)))
    return table


def _rest(table):
    out = {}

    def place(bone_id, seen):
        if bone_id in out:
            return out[bone_id]
        parent, offset = table[bone_id]
        if parent in table and parent not in seen:
            base = place(parent, seen | {bone_id})
            out[bone_id] = tuple(b + o for b, o in zip(base, offset))
        else:
            out[bone_id] = tuple(float(o) for o in offset)
        return out[bone_id]

    for bone_id in table:
        place(bone_id, frozenset())
    return out


def bone_rest_positions(bin_bytes):
    """{bone id: rest position in model space} of a .bin's bone table."""
    return _rest(_table(bin_bytes))


def weighted_bones(bin_bytes):
    """Ids of the bones some vertex of the .bin is weighted to."""
    parsed = _parse(bin_bytes)
    maps = list(parsed.weights)
    used = set()
    for index in set(parsed.indexes or []):
        if index < len(maps):
            wm = maps[index]
            used.update(wm.bone_ids[i] for i in range(wm.count) if wm.weights[i])
    return used


@dataclass
class BoneMap:
    mapping: dict = field(default_factory=dict)     # cutscene id -> gameplay id
    delta: dict = field(default_factory=dict)       # cutscene id -> gameplay rest - cutscene rest
    unmatched: list = field(default_factory=list)   # cutscene ids that fell to an ancestor


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def build_bone_map(cut_bin, gp_bin):
    """The BoneMap from the skeleton of `cut_bin` to that of `gp_bin`."""
    cut_table, gp_table = _table(cut_bin), _table(gp_bin)
    cut_pos, gp_pos = _rest(cut_table), _rest(gp_table)
    result = BoneMap()

    def nearest(p):
        return min(gp_pos, key=lambda g: math.dist(p, gp_pos[g]))

    for bone_id, p in cut_pos.items():
        if bone_id in gp_pos:
            distance = math.dist(p, gp_pos[bone_id])
            if distance < REPOSE_LIMIT:
                result.mapping[bone_id] = bone_id
                result.delta[bone_id] = ZERO if distance < SAME_POSITION else _sub(gp_pos[bone_id], p)
                continue
        if gp_pos:
            g = nearest(p)
            if math.dist(p, gp_pos[g]) < NEAR:
                result.mapping[bone_id] = g
                result.delta[bone_id] = _sub(gp_pos[g], p)

    _fall_back(result, cut_table, cut_pos, gp_pos, nearest)
    return result


def _fall_back(result, cut_table, cut_pos, gp_pos, nearest):
    def ancestor_mapped(bone_id):
        seen = set()
        parent = cut_table[bone_id][0]
        while parent in cut_table and parent not in seen:
            if parent in result.mapping:
                return parent
            seen.add(parent)
            parent = cut_table[parent][0]
        return None

    for bone_id in sorted(cut_pos):
        if bone_id in result.mapping or not gp_pos:
            continue
        result.unmatched.append(bone_id)
        anc = ancestor_mapped(bone_id)
        if anc is not None:
            result.mapping[bone_id] = result.mapping[anc]
            result.delta[bone_id] = result.delta[anc]
        else:
            g = nearest(cut_pos[bone_id])
            result.mapping[bone_id] = g
            result.delta[bone_id] = _sub(gp_pos[g], cut_pos[bone_id])


# --------------------------------------------------------------- blender side
def gameplay_parents(gp_bin):
    """{bone id: parent id} of a gameplay part's bone table."""
    return {bone_id: parent for bone_id, (parent, _offset) in _table(gp_bin).items()}


def _fold(bone_id, keep, parents):
    """`bone_id`, or the nearest ancestor of it in `keep`, or None."""
    seen = set()
    while bone_id is not None and bone_id not in keep and bone_id not in seen:
        seen.add(bone_id)
        bone_id = parents.get(bone_id)
    return bone_id if bone_id in keep else None


FINGERS = 4


def hand_bones(gp_bin, other_bins):
    """The bones gameplay draws hands on: a bone with at least FINGERS
    children (the fingers) that another part is held by alone, or with only
    its parent (Ashley's hand poses: bones 9/10 and 15/16). Not told by
    the part's group: her left hand poses sort into the head group."""
    parents = gameplay_parents(gp_bin)
    children = {}
    for bone, parent in parents.items():
        children.setdefault(parent, []).append(bone)
    out = set()
    for data in other_bins:
        bones = weighted_bones(data)
        for bone in bones:
            if len(children.get(bone, [])) >= FINGERS and bones <= {bone, parents.get(bone)}:
                out.add(bone)
    return out


def _drawn_elsewhere(bone_id, keep, elsewhere, parents, hands=frozenset()):
    """Whether gameplay draws what `bone_id` holds in another part: the bone
    is in `elsewhere`, or its first ancestor that any part uses is (Ada's
    cutscene fingers, bones no gameplay part weights, hang from the hand
    bones her hand parts use). A bone of the hand parts (`hands`), or a
    finger below one, counts even when this part uses it too (Ashley's body
    touches bones 10/16 at the wrists)."""
    seen = set()
    while bone_id is not None and bone_id not in seen:
        if bone_id in hands:
            return True
        if bone_id in keep:
            return False
        if bone_id in elsewhere:
            return True
        seen.add(bone_id)
        bone_id = parents.get(bone_id)
    return False


SHIPPED_TOLERANCE = 0.0025     # Blender units (2.5 mm): a nudge, not a new surface


def original_positions(bin_bytes):
    """A KD-tree of a part's vertex positions as imported (Blender space):
    what the game shipped, against what a modder added."""
    from mathutils.kdtree import KDTree
    from .mesh import _yz_flip
    positions = _parse(bin_bytes).vertex_positions
    tree = KDTree(len(positions))
    for i, v in enumerate(positions):
        tree.insert(_yz_flip(v.x, v.y, v.z), i)
    tree.balance()
    return tree


def convert_objects(objs, bone_map, keep, elsewhere=frozenset(), parents=None, hands=frozenset(),
                    originals=None):
    """Copies of the meshes `objs` (a cutscene part) rigged to the gameplay
    skeleton: vertex groups renumbered through `bone_map` (two cutscene
    bones on one gameplay bone add up) and each vertex moved by the weighted
    rest-pose difference of its bones.

    The gameplay part is weighted to the bones in `keep` only. A vertex held
    mostly by a bone gameplay draws in another part (`elsewhere`: Ashley's
    fingers, in her hand parts) is dropped with its faces; any other weight
    outside `keep` moves up `parents` (gameplay bone -> parent) to the first
    bone in `keep` (the eyes onto the head). The originals are left as
    they are."""
    parents = parents or {}
    import bmesh
    import bpy
    from mathutils import Vector
    from .mesh import _yz_flip

    out = []
    for obj in objs:
        new = obj.copy()
        new.data = obj.data.copy()
        for col in obj.users_collection:
            col.objects.link(new)
        # The cutscene part's bone table record ("cie.bone_ids", parents...)
        # is not the gameplay part's: written out, the gameplay body lost
        # bones its skeleton has. The gameplay part gives its own on attach.
        for key in [k for k in new.keys() if k.startswith("cie.")]:
            del new[key]
        for mod in [m for m in new.modifiers if m.type == "ARMATURE"]:
            new.modifiers.remove(mod)
        if new.data.shape_keys:
            new.shape_key_clear()
        names = {g.index: g.name for g in new.vertex_groups}
        # Only what the game shipped is dropped for being drawn elsewhere
        # (its hands, fingers): what the modder added stays and follows the
        # bones this part uses - a jacket's cuffs on the hand bones were cut.
        shipped = [originals is None or originals.find(v.co)[2] <= SHIPPED_TOLERANCE
                   for v in new.data.vertices]
        per_vertex = []
        for v in new.data.vertices:
            weights = {}
            shift = Vector((0.0, 0.0, 0.0))
            total = sum(g.weight for g in v.groups if names.get(g.group, "").isdigit())
            for g in v.groups:
                name = names.get(g.group, "")
                if not name.isdigit() or g.weight <= 0:
                    continue
                cut_id = int(name)
                gp_id = bone_map.mapping.get(cut_id, cut_id)
                weights[gp_id] = weights.get(gp_id, 0.0) + g.weight
                shift += Vector(_yz_flip(*bone_map.delta.get(cut_id, ZERO))) * (g.weight / total)
            v.co += shift
            per_vertex.append(weights)
        new.vertex_groups.clear()
        groups = {}
        drop = set()
        for index, weights in enumerate(per_vertex):
            dominant = max(weights, key=weights.get) if weights else None
            if dominant is not None and shipped[index] and \
                    _drawn_elsewhere(dominant, keep, elsewhere, parents, hands):
                drop.add(index)
                continue
            kept = {}
            for bone_id, weight in weights.items():
                target = _fold(bone_id, keep, parents)
                if target is not None:
                    kept[target] = kept.get(target, 0.0) + weight
            if weights and not kept:
                drop.add(index)
                continue
            total = sum(kept.values())
            for bone_id, weight in kept.items():
                if bone_id not in groups:
                    groups[bone_id] = new.vertex_groups.new(name=str(bone_id))
                groups[bone_id].add([index], weight / total, "REPLACE")
        if drop:
            bm = bmesh.new()
            bm.from_mesh(new.data)
            bm.verts.ensure_lookup_table()
            faces = {f for i in drop for f in bm.verts[i].link_faces}
            bmesh.ops.delete(bm, geom=list(faces), context="FACES")
            loose = [v for v in bm.verts if not v.link_faces]
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
            bm.to_mesh(new.data)
            bm.free()
        new.data.update()
        if len(new.data.polygons):
            out.append(new)
        else:
            bpy.data.objects.remove(new)
    return out
