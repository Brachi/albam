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
    return result
