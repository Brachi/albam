"""Whole-character workflow for RE4 UHD in Blender.

A character archive (Em/plXX.udas) holds its model as many separate .bin
entries, and the game needs them separate: the face carries the facial bones,
the hands come as several poses the game swaps between, accessories are
toggled. Importing them one by one is tedious, so this module imports a
character in one go - every part on one shared armature - and organises the
parts the way an MT Framework character feels in albam: Head & hair, Body,
Hands, Accessories. Each part stays its own asset, so export still writes
each entry back where it came from.

Editing a group "as one" uses Blender's own multi-object edit mode (every
mesh of the group enters Edit Mode together), which keeps each part's
custom normals, shape keys and properties intact - nothing is merged.
"""
import array
import hashlib
import struct

import bpy

from ...registry import blender_registry
from ...blender_ui.error_handling import handle_operator_exception

APP_ID = "re4uhd"
FINGERPRINT_PROPERTY = "cie.import_fingerprint"
GROUP_PROPERTY = "cie.group"
ASSEMBLY_PROPERTY = "cie.assembly"

GROUPS = (
    ("head", "Head & hair"),
    ("body", "Body"),
    ("hands", "Hands"),
    ("accessories", "Accessories"),
)
GROUP_LABELS = dict(GROUPS)
ALT_POSES = "alternate poses"
# Leon's family of skeletons numbers the facial bones 26..85 (measured on
# pl00/08/09/10/19: the head, face and hair parts are the only ones that use
# them). Other characters may number differently; a part that is misfiled
# only lands in another collection, it exports the same.
FACE_BONES = range(26, 86)


# --------------------------------------------------------------- pure logic
FINGER_CHAINS = 3


def hand_bones_of(parents):
    """The bones holding fingers in a skeleton ({bone: parent}): at least
    FINGER_CHAINS children that each start a chain of exactly three bones.
    The head bone has more children (the face) but they hang loose; the
    trunk's (arms, neck) run longer."""
    children = {}
    for bone, parent in parents.items():
        children.setdefault(parent, []).append(bone)

    def depth(bone):
        kids = children.get(bone, [])
        return 1 + (max(depth(k) for k in kids) if kids else 0)

    return {b for b, kids in children.items()
            if sum(1 for k in kids if depth(k) == 3) >= FINGER_CHAINS}


def _held_by_one_hand(bone_ids, weighted_bones, hand_bones, parents):
    """A hand pose: weighted to one hand bone (and its parent, the forearm)
    only, its table naming no bone twice (Ada's knife names 9 twice) and
    nothing of the other arm (Leon's knife names both)."""
    weighted = set(weighted_bones)
    held = weighted & hand_bones
    if len(held) != 1 or len(bone_ids) != len(set(bone_ids)):
        return False
    hand = next(iter(held))
    if not weighted <= {hand, parents.get(hand)}:
        return False

    def arm(bone):                      # the bones from a hand up to the trunk's fork
        out = []
        while bone in parents and bone not in out:
            out.append(bone)
            bone = parents[bone]
        return out
    own = set(arm(hand))
    others = set().union(*(set(arm(h)) for h in hand_bones if h != hand)) - own
    return not (set(bone_ids) & others)


def classify_part(bone_ids, full_skeleton_size, weighted_bones=None, hand_bones=None, parents=None):
    """Which group a part belongs to, from the bone ids its table names and,
    when known, the bones its vertices are weighted to.

    A part rigidly on one bone is an attached object even when its table
    names the whole skeleton: Ada's pl16_010 and Leon's pl00_009 are the
    knife (all on bone 10), shown only while it is used. Taken for body
    pieces, the knife got half of a replaced body - the trousers never
    showed, and drawing the knife sank Ada into the floor and crashed."""
    ids = set(bone_ids)
    n = len(ids)
    if full_skeleton_size and n >= 0.8 * full_skeleton_size:
        if weighted_bones is not None and len(set(weighted_bones)) <= 1:
            return "accessories"
        return "body"
    # Hand poses told by the skeleton: the table alone filed Ashley's left
    # hands (a finger bone in their table) under the head and Ada's hand
    # poses (one arm's chain in the table) under the accessories.
    if hand_bones and parents and weighted_bones and \
            _held_by_one_hand(list(bone_ids), weighted_bones, hand_bones, parents):
        return "hands"
    if any(b in FACE_BONES for b in ids) and n <= 60:
        return "head"
    if n == 2 and 0 not in ids:
        return "hands"
    return "accessories"


def bin_weighted_bones(bin_bytes):
    """The bone ids a .bin's vertices are weighted to (non-zero weights)."""
    from .structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    return sorted({w.bone_ids[k] for w in parsed.weights for k in range(3) if w.weights[k]})


def bin_bone_ids(bin_bytes):
    from .structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    return [bone.bone_id for bone in parsed.bones]


def bin_bone_parents(bin_bytes):
    """{bone id: parent id} of a .bin's bone table (the first of a repeated id)."""
    from .structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    out = {}
    for bone in parsed.bones:
        out.setdefault(bone.bone_id, bone.parent)
    return out


def is_mesh_bin(data):
    return len(data) >= 0x60 and struct.unpack_from("<I", data, 0x20)[0] & 0x80000000


def plan_parts(entries):
    """[(vfile-like, group, bone_ids, is_alternate_pose)] in import order.

    `entries` is [(vfile-like, bone_ids)] or [(vfile-like, bone_ids,
    weighted bone ids)] (see classify_part). The part with the most bones is
    imported first, so the shared armature it creates covers every bone the
    later parts weight to. Hands sharing one bone set are poses of one hand:
    the first stays visible, the others are flagged alternate.
    """
    full = max((len(set(e[1])) for e in entries), default=0)
    ordered = sorted(entries, key=lambda e: (-len(set(e[1])), getattr(e[0], "display_name", "")))
    # the skeleton every part's table is a piece of (4th element: {bone: parent})
    parents = {}
    for entry in ordered:
        for bone, parent in (entry[3] if len(entry) > 3 else {}).items():
            parents.setdefault(bone, parent)
    hands = hand_bones_of(parents) if parents else set()
    seen_hand_sets = set()
    plan = []
    for entry in ordered:
        vfile, ids = entry[0], entry[1]
        group = classify_part(ids, full, entry[2] if len(entry) > 2 else None, hands, parents)
        alternate = False
        if group == "hands":
            key = tuple(sorted(set(ids)))
            alternate = key in seen_hand_sets
            seen_hand_sets.add(key)
        plan.append((vfile, group, ids, alternate))
    return plan


# --------------------------------------------------------------- blender side
def asset_meshes(asset_obj):
    if asset_obj.type == "MESH":
        return [asset_obj]
    return sorted((c for c in asset_obj.children_recursive if c.type == "MESH"), key=lambda o: o.name)


def fingerprint(asset_obj):
    """A hash of what a part's export is built from: geometry, UVs, weights,
    material/image bindings and placement. Equal before and after means the
    part was not edited, so a whole-character export can leave it out."""
    h = hashlib.sha1()
    for obj in asset_meshes(asset_obj):
        me = obj.data
        h.update(obj.name.encode())
        h.update(struct.pack("16f", *[v for row in obj.matrix_local for v in row]))
        co = array.array("f", [0.0]) * (len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        h.update(co.tobytes())
        loops = array.array("i", [0]) * len(me.loops)
        me.loops.foreach_get("vertex_index", loops)
        h.update(loops.tobytes())
        mats = array.array("i", [0]) * len(me.polygons)
        me.polygons.foreach_get("material_index", mats)
        h.update(mats.tobytes())
        for layer in me.uv_layers:
            uv = array.array("f", [0.0]) * (len(me.loops) * 2)
            layer.data.foreach_get("uv", uv)
            h.update(uv.tobytes())
        names = [g.name for g in obj.vertex_groups]
        for v in me.vertices:
            for g in v.groups:
                h.update(struct.pack("<If", g.group, round(g.weight, 5)))
        h.update(repr(names).encode())
        for slot in obj.material_slots:
            mat = slot.material
            h.update((mat.name if mat else "-").encode())
            if mat and mat.node_tree:
                for node in mat.node_tree.nodes:
                    image = getattr(node, "image", None)
                    if image is not None:
                        h.update(image.name.encode())
        if me.shape_keys:
            for key in me.shape_keys.key_blocks:
                kco = array.array("f", [0.0]) * (len(key.data) * 3)
                key.data.foreach_get("co", kco)
                h.update(key.name.encode() + kco.tobytes())
    return h.hexdigest()


def is_unedited(asset_obj):
    stored = asset_obj.get(FINGERPRINT_PROPERTY)
    return bool(stored) and stored == fingerprint(asset_obj)


def _move_to_collection(obj, collection):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    collection.objects.link(obj)


def _layer_collection(layer, collection):
    if layer.collection == collection:
        return layer
    for child in layer.children:
        found = _layer_collection(child, collection)
        if found:
            return found
    return None


def cutscene_source_for(rel):
    """(cutscene target, its canonical .evd) when the catalog says a gameplay
    model is better edited from its cutscene model (`cutscene_target`:
    Ashley's normal and Pop Star outfits, pl15 through Pop Star's `twins`,
    pl21 through the normal outfit's `layout_twins`), else None."""
    from .chararc import load_catalog
    wanted = (rel or "").replace("\\", "/").lower()
    for char_id, char in load_catalog().get("characters", {}).items():
        targets = char.get("targets", [])
        for target in targets:
            names = [target.get("model", "")] + target.get("twins", [])
            names += [t["model"] for t in target.get("layout_twins", [])]
            if wanted not in (n.lower() for n in names) or not target.get("cutscene_target"):
                continue
            cut = next((t for t in targets if t.get("id") == target["cutscene_target"]), None)
            if cut and cut.get("canonical"):
                return cut, cut["canonical"], char_id
    return None


# The character an assembly was imported as: a cutscene holds several (Leon
# and Ashley share hers), and the file alone names the first one listed.
CHARACTER_PROPERTY = "cie.character"


def import_character(context, root, char_id=None):
    """Import every mesh part of the archive `root` (a VFS root item) and
    organise it - as character `char_id` when given (a cutscene holds
    several). Returns (assembly collection, {group: [asset objects]})."""
    from .chararc import bio4_relative, catalog_lookup, load_catalog

    vfs = context.scene.albam.vfs
    _bio4, rel = bio4_relative(root.absolute_path or "")
    char_id, target = catalog_lookup(rel or "", char_id=char_id)
    # A cutscene archive holds many models; only the character's own parts,
    # as the catalog lists them, are imported - grouped by their known role.
    parts = (target or {}).get("parts") if (rel or "").lower().endswith(".evd") else None

    entries = []
    for vf in vfs.file_list:
        if vf.tree_node.root_id != root.name or vf.is_root:
            continue
        if not vf.display_name.lower().endswith(".bin"):
            continue
        if parts is not None and vf.relative_path.replace("\\", "/").lstrip("/") not in parts:
            continue
        data = vf.get_bytes()
        if is_mesh_bin(data):
            entries.append((vf, bin_bone_ids(data), bin_weighted_bones(data), bin_bone_parents(data)))
    if not entries:
        raise ValueError(f"{root.display_name} holds no mesh .bin of a known character to import")

    stem = root.display_name.split(".")[0]
    title = stem
    if char_id:
        display = load_catalog()["characters"][char_id]["display"]
        costume = (target or {}).get("id", "").split(".")[-1]
        if parts is not None:
            costume = "cutscene parts"
        title = f"{stem} - {display}" + (f" ({costume})" if costume else "")

    assembly = bpy.data.collections.new(title)
    assembly[ASSEMBLY_PROPERTY] = root.display_name
    if char_id:
        assembly[CHARACTER_PROPERTY] = char_id
    context.scene.collection.children.link(assembly)
    group_cols = {}
    for key, label in GROUPS:
        col = bpy.data.collections.new(f"{stem} {label}")
        col[GROUP_PROPERTY] = key
        assembly.children.link(col)
        group_cols[key] = col
    alt_col = bpy.data.collections.new(f"{stem} {GROUP_LABELS['hands']} - {ALT_POSES}")
    alt_col[GROUP_PROPERTY] = "hands"
    group_cols["hands"].children.link(alt_col)

    import_function = blender_registry.import_registry[(APP_ID, "bin")]
    export_function = blender_registry.export_registry.get((APP_ID, "bin"))
    asset_type = blender_registry.albam_asset_types.get((APP_ID, "bin"), "")
    by_group = {key: [] for key, _ in GROUPS}
    skeleton = None
    for vfile, group, _ids, alternate in plan_parts(entries):
        if parts is not None:
            group = parts[vfile.relative_path.replace("\\", "/").lstrip("/")].get("group", group)
            alternate = False
        before = set(bpy.data.objects)
        vfs.file_list_selected_index = vfs.file_list.find(vfile.name)
        asset = import_function(vfile, context)
        asset.albam_asset.original_bytes = vfile.get_bytes()
        asset.albam_asset.app_id = vfile.app_id
        asset.albam_asset.relative_path = vfile.relative_path
        asset.albam_asset.extension = vfile.extension
        asset.albam_asset.asset_type = asset_type
        if export_function:
            item = context.scene.albam.exportable.file_list.add()
            item.bl_object = asset
        new_objects = set(bpy.data.objects) - before
        if asset.type == "ARMATURE" and skeleton is None:
            skeleton = asset
            _move_to_collection(asset, assembly)
            new_objects.discard(asset)
        target_col = alt_col if alternate else group_cols[group]
        for obj in new_objects:
            if obj.type == "ARMATURE" and obj is not asset:
                continue
            _move_to_collection(obj, target_col)
        asset[GROUP_PROPERTY] = group
        asset[FINGERPRINT_PROPERTY] = fingerprint(asset)
        by_group[group].append(asset)

    layer = _layer_collection(context.view_layer.layer_collection, alt_col)
    if layer:
        layer.hide_viewport = True      # the eye icon: poses stay exportable
    for key, col in group_cols.items():
        if not col.objects and not col.children:
            bpy.data.collections.remove(col)
    if not alt_col.objects:
        bpy.data.collections.remove(alt_col)
    return assembly, by_group


def assembly_of(obj):
    """The assembly collection an object belongs to, or None."""
    for col in bpy.data.collections:
        if col.get(ASSEMBLY_PROPERTY) and obj.name in col.all_objects:
            return col
    return None


def assembly_assets(assembly):
    """Every part asset object of an assembly (armature or empties)."""
    return [o for o in assembly.all_objects
            if o.get(GROUP_PROPERTY) and o.albam_asset.app_id == APP_ID]


# --------------------------------------------------------------- simple view
# One editable object per group - Head (head + face + hair), Body, Hands -
# the way a Revelations 2 character is three files. The game still needs its
# parts, so each face of a group object remembers the part it came from (the
# PART_ATTRIBUTE face attribute); export splits the object back into them
# (sync_group). Joining and splitting back is lossless - positions, UVs,
# custom normals and weights come back identical (verified on Leon's head) -
# and a part whose share of the object did not change is not rewritten at
# all, which keeps what a split cannot carry, like the face's shape keys.
GROUP_OBJECT_PROPERTY = "cie.group_object"
PARTS_PROPERTY = "cie.parts"
PART_SIGNATURES_PROPERTY = "cie.part_signatures"
ALTERNATES_PROPERTY = "cie.alternates"
GROUP_FINGERPRINT_PROPERTY = "cie.group_fingerprint"
PART_ATTRIBUTE = "cie_part"
# (key, label, game group, which of the group's parts). The hair stays an
# object of its own: a new head usually goes with the character's hair, or
# a hair of its own replaced separately.
SIMPLE_GROUPS = (("head", "Head (head + face)", "head", "not hair"),
                 ("hair", "Hair", "head", "hair"),
                 ("body", "Body", "body", "all"),
                 ("hands", "Hands", "hands", "all"))


HAIR_MIN_MATERIALS = 10


def hair_parts(parts):
    """The hair among a head group's parts: the part with the most materials
    (Leon's hair is 39 alpha-tested strand materials, against 6 for the head
    and 1 for the face), when the group has more than two parts.

    With just two (Ada in the dress, pl02: head and face in one part with 4
    materials, hair with 40) the hair is told apart only when it clearly is
    one: many strand materials, several times the other part's."""
    def materials(a):
        return sum(len(m.data.materials) for m in asset_meshes(a))
    if len(parts) < 2:
        return []
    hair = max(parts, key=materials)
    if len(parts) == 2:
        other = min(parts, key=materials)
        if materials(hair) < HAIR_MIN_MATERIALS or materials(hair) < 3 * max(materials(other), 1):
            return []
    return [hair]


MAX_PART_CORNERS = 0xFFFF
# Room kept free in each part a spill fills: the count of what lands there is an
# estimate (strips form anew once pieces share a mesh) - 18 corners over the
# limit on Leon's body (pl08_006) filled to 65531.
SPILL_MARGIN = 1024


def entry_number(asset):
    stem = asset.albam_asset.relative_path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    digits = stem.rpartition("_")[2]
    return int(digits) if digits.isdigit() else 1 << 20


def mesh_signature(obj, me=None):
    """An order-independent hash of a mesh's geometry, UVs, materials and
    weights - equal for a part split back out unchanged."""
    me = me or obj.data
    names = {g.index: g.name for g in obj.vertex_groups}
    h = hashlib.sha1()
    co = sorted((round(v.co.x, 5), round(v.co.y, 5), round(v.co.z, 5)) for v in me.vertices)
    h.update(repr(co).encode())
    h.update(str(len(me.polygons)).encode())
    if me.uv_layers:
        uv = sorted((round(d.uv.x, 5), round(d.uv.y, 5)) for d in me.uv_layers[0].data)
        h.update(repr(uv).encode())

    def material_name(p):
        ok = p.material_index < len(me.materials) and me.materials[p.material_index]
        return me.materials[p.material_index].name if ok else "-"
    mats = sorted(material_name(p) for p in me.polygons)
    h.update(repr(mats).encode())
    w = sorted(tuple(sorted((names.get(g.group, "?"), round(g.weight, 4)) for g in v.groups))
               for v in me.vertices)
    h.update(repr(w).encode())
    return h.hexdigest()


def group_objects(assembly):
    return [o for o in assembly.all_objects if o.get(GROUP_OBJECT_PROPERTY)]


def group_object_parts(gobj):
    return [bpy.data.objects[n] for n in gobj.get(PARTS_PROPERTY, []) if n in bpy.data.objects]


def _alt_collection_objects(assembly):
    alts = set()
    for col in assembly.children_recursive:
        if col.name.endswith(ALT_POSES):
            alts.update(col.all_objects)
    return alts


def build_group_objects(context, assembly):
    """Create the Head / Body / Hands objects of an imported character and
    hide the parts underneath them. Returns the created objects."""
    import json
    stem = (assembly.get(ASSEMBLY_PROPERTY) or assembly.name).split(".")[0]
    alts = _alt_collection_objects(assembly)
    created = []
    behind = set()
    for key, label, game_group, which in SIMPLE_GROUPS:
        assets = [a for a in assembly_assets(assembly) if a.get(GROUP_PROPERTY) == game_group]
        parts = sorted((a for a in assets if not any(m in alts for m in asset_meshes(a))), key=entry_number)
        alternates = [a for a in assets if a not in parts]
        if game_group == "head":
            hair = hair_parts(parts)
            parts = hair if which == "hair" else [p for p in parts if p not in hair]
            assets = parts
        if not parts:
            continue
        dups = []
        for i, part in enumerate(parts):
            for m in asset_meshes(part):
                d = m.copy()
                d.data = m.data.copy()
                if d.data.shape_keys:
                    d.shape_key_clear()
                context.scene.collection.objects.link(d)
                attr = d.data.attributes.new(PART_ATTRIBUTE, "INT", "FACE")
                attr.data.foreach_set("value", [i] * len(d.data.polygons))
                world = m.matrix_world.copy()
                d.parent = None
                d.matrix_world = world
                for key_name in [k for k in d.keys() if k.startswith("cie.")]:
                    del d[key_name]
                dups.append(d)
        if len(dups) > 1:
            with context.temp_override(active_object=dups[0], object=dups[0], selected_objects=dups,
                                       selected_editable_objects=dups):
                bpy.ops.object.join()
        gobj = dups[0]
        gobj.name = f"{stem} {label}"
        gobj.data.name = gobj.name
        gobj[GROUP_OBJECT_PROPERTY] = key
        gobj[PARTS_PROPERTY] = [p.name for p in parts]
        gobj[ALTERNATES_PROPERTY] = [p.name for p in alternates]
        gobj[PART_SIGNATURES_PROPERTY] = json.dumps(
            [mesh_signature(asset_meshes(p)[0]) for p in parts])
        gobj[GROUP_FINGERPRINT_PROPERTY] = mesh_signature(gobj)
        for col in list(gobj.users_collection):
            col.objects.unlink(gobj)
        assembly.objects.link(gobj)
        for part in assets:
            for m in asset_meshes(part):
                m.hide_render = True
                behind.add(m)
        created.append(gobj)
    _hide_parts_behind(context, behind)
    return created


def _hide_parts_behind(context, meshes):
    """Hide the parts the group objects stand for. A game group's collection
    (pl0b Body...) holding nothing else is hidden as a whole, the eye icon:
    Alt+H (Show Hidden) clears only objects' own hiding, and brought every
    part back on top of the group objects - two bodies in the viewport.
    Showing the collection is then all it takes to work part by part."""
    cols = {c for m in meshes for c in m.users_collection}
    hidden_cols = set()
    for col in cols:
        others = [o for o in col.all_objects if o.type == "MESH" and o not in meshes]
        layer = _layer_collection(context.view_layer.layer_collection, col)
        if layer and not col.get(ASSEMBLY_PROPERTY) and not others:
            layer.hide_viewport = True
            hidden_cols.add(col)
    for m in meshes:
        if not hidden_cols.intersection(m.users_collection):
            m.hide_set(True)


def _split_out(gobj, face_indices, part_obj):
    """A new mesh holding only `face_indices` of `gobj`, in `part_obj`'s
    local space, with only the materials those faces use."""
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(gobj.data)
    bm.faces.ensure_lookup_table()
    keep = set(face_indices)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.index not in keep], context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    used = sorted({f.material_index for f in bm.faces})
    remap = {old: new for new, old in enumerate(used)}
    for f in bm.faces:
        f.material_index = remap[f.material_index]
    bmesh.ops.transform(bm, matrix=part_obj.matrix_world.inverted() @ gobj.matrix_world, verts=bm.verts)
    me = bpy.data.meshes.new(part_obj.data.name)
    bm.to_mesh(me)
    bm.free()
    for old in used:
        me.materials.append(gobj.data.materials[old] if old < len(gobj.data.materials) else None)
    return me


def _islands(me, face_indices):
    """Connected groups of faces (sharing vertices) among `face_indices`."""
    faces = set(face_indices)
    by_vert = {}
    for fi in faces:
        for vi in me.polygons[fi].vertices:
            by_vert.setdefault(vi, []).append(fi)
    seen, islands = set(), []
    for start in faces:
        if start in seen:
            continue
        stack, island = [start], []
        seen.add(start)
        while stack:
            fi = stack.pop()
            island.append(fi)
            for vi in me.polygons[fi].vertices:
                for nb in by_vert[vi]:
                    if nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
        islands.append(island)
    return islands


def estimate_corners(me, faces=None):
    """The face corners the exporter will write for `faces` of mesh `me`
    (all of them by default), counted the way it builds them: triangles per
    material, a corner per distinct vertex + UV + normal, laid out by the
    same triangle-strip builder (mesh._strips_from_triangles) - a corner is
    shared only along a strip, so the count tracks the triangle count, not
    the vertex count (a grid needs about two per vertex). Normals are merged
    with the exporter's own clustering (mesh._normal_clusters); weights are
    per vertex, so they never split a corner the vertex key does not.
    Islands share no vertices, so their counts add up."""
    from .mesh import _normal_clusters, _strips_from_triangles
    uv = me.uv_layers.active.data if me.uv_layers.active else None
    clusters = _normal_clusters(me)
    loops = me.loops
    polys = me.polygons if faces is None else [me.polygons[f] for f in faces]
    ids = {}
    by_material = {}

    def corner(li):
        u = uv[li].uv if uv is not None else (0.0, 0.0)
        key = (loops[li].vertex_index, clusters[li], u[0], u[1])
        return ids.setdefault(key, len(ids))

    for p in polys:
        li = list(p.loop_indices)
        tris = by_material.setdefault(p.material_index, [])
        for i in range(1, len(li) - 1):
            tris.append((corner(li[0]), corner(li[i]), corner(li[i + 1])))
    return sum(len(strip) for tris in by_material.values() for strip in _strips_from_triangles(tris))


SPLIT_TARGET_CORNERS = 60000


def _fitting_islands(me, face_indices):
    """[(faces, corners)] for the islands of `face_indices`, an island too
    big for one part (a whole new body is often a single connected mesh)
    cut into chunks of neighbouring faces that each fit. A cut duplicates
    the vertices along it, at the same place with the same normals, so it
    does not show."""
    out = []
    for isl in _islands(me, face_indices):
        c = estimate_corners(me, isl)
        if c <= MAX_PART_CORNERS:
            out.append((isl, c))
            continue
        order = _faces_in_walk_order(me, isl)
        n = -(-c // SPLIT_TARGET_CORNERS)
        while True:
            size = -(-len(order) // n)
            chunks = [order[k:k + size] for k in range(0, len(order), size)]
            counted = [(ch, estimate_corners(me, ch)) for ch in chunks]
            if all(cc <= MAX_PART_CORNERS for _ch, cc in counted):
                out.extend(counted)
                break
            n += 1
    return out


def _faces_in_walk_order(me, faces):
    """`faces` ordered by a breadth-first walk over shared vertices, so a run
    of them is a compact patch of surface."""
    faces = list(faces)
    pool = set(faces)
    by_vert = {}
    for fi in faces:
        for vi in me.polygons[fi].vertices:
            by_vert.setdefault(vi, []).append(fi)
    order, seen = [], set()
    from collections import deque
    for start in faces:
        if start in seen:
            continue
        queue = deque([start])
        seen.add(start)
        while queue:
            fi = queue.popleft()
            order.append(fi)
            for vi in me.polygons[fi].vertices:
                for nb in by_vert[vi]:
                    if nb in pool and nb not in seen:
                        seen.add(nb)
                        queue.append(nb)
    return order


def _partition(gobj, n_parts, targets=None):
    """{part index: [face index]} from the face attribute (new faces, which
    carry 0 or nothing, go to the group's main part, index 0), with any part
    over the corner limit spilling whole islands into parts with room - only
    into `targets` (part indices; all by default), see drawn_rigidly."""
    me = gobj.data
    attr = me.attributes.get(PART_ATTRIBUTE)
    values = [0] * len(me.polygons)
    if attr is not None and attr.domain == "FACE":
        attr.data.foreach_get("value", values)
    parts = {i: [] for i in range(n_parts)}
    for fi, v in enumerate(values):
        parts[v if 0 <= v < n_parts else 0].append(fi)

    # Islands share no vertices, so corner counts add up: kept per part and
    # updated as islands move, rather than recounted for every island.
    totals = {i: estimate_corners(me, parts[i]) if parts[i] else 0 for i in range(n_parts)}
    for i in range(n_parts):
        if totals[i] <= MAX_PART_CORNERS:
            continue
        islands = sorted(_fitting_islands(me, parts[i]), key=lambda ic: -ic[1])
        keep, spill = [], []
        total = 0
        for isl, c in islands:
            if total + c <= MAX_PART_CORNERS:
                keep.append(isl)
                total += c
            else:
                spill.append((isl, c))
        parts[i] = [f for isl in keep for f in isl]
        totals[i] = total
        for isl, c in spill:
            allowed = range(n_parts) if targets is None else targets
            target = next((j for j in sorted(allowed) if j != i and totals[j] + c <= MAX_PART_CORNERS), None)
            if target is None:
                raise _too_heavy(gobj.name, estimate_corners(me), meshes=[gobj])
            parts[target].extend(isl)
            totals[target] += c
    return parts


def is_rigid_attachment(asset):
    """True for a part whose imported mesh sits on a single bone - the
    knife and the like (see classify_part), checked on the Blender side for
    characters imported before the grouping told them apart."""
    own = [m for m in asset_meshes(asset) if m.get("cie.bone_ids")]
    for m in own:
        used = {g.group for v in m.data.vertices for g in v.groups if g.weight > 0}
        if len(used) > 1:
            return False
    return bool(own)


def drawn_rigidly(asset):
    """True for a part whose .bin in the game has a single weight combination.
    The game draws such a part with that one blend whatever the file holds:
    Leon's RE8 body spilled into pl08_006/012 (holster pieces, one blend of
    bones 2 and 11) came out shattered in game, and Ada's knife (pl16_010)
    is one too. Never a place for geometry another part cannot hold."""
    from .structs.re4_uhd_bin import Re4UhdBin
    data = bytes(asset.albam_asset.original_bytes)
    if not data:
        return False
    try:
        parsed = Re4UhdBin.from_bytes(data)
        parsed._read()
    except Exception:
        return False
    return len(parsed.weights) <= 1


def flat_shading_note(objs):
    """A note naming the meshes in `objs` that are mostly flat shaded and
    would write clearly fewer face corners smooth, with the counts; "" when
    none. Flat, every face has its own normal, so a vertex is written once
    per face around it and the strips break at every triangle: Leon's RE8
    body (5 meshes, all flat) came to 177229 face corners, about 109000
    smooth. The meshes are left as they were."""
    found, now_total, smooth_total = [], 0, 0
    for obj in objs:
        me = getattr(obj, "data", None)
        if getattr(obj, "type", "") != "MESH" or not me.polygons:
            continue
        flags = [False] * len(me.polygons)
        me.polygons.foreach_get("use_smooth", flags)
        if sum(flags) * 2 >= len(flags):
            continue
        now = estimate_corners(me)
        me.polygons.foreach_set("use_smooth", [True] * len(flags))
        try:
            smooth = estimate_corners(me)
        finally:
            me.polygons.foreach_set("use_smooth", flags)
        if now - smooth > max(100, now // 10):
            found.append(obj.name)
            now_total += now
            smooth_total += smooth
    if not found:
        return ""
    return (f"{', '.join(found)} {'is' if len(found) == 1 else 'are'} flat shaded: {now_total} face corners "
            f"now, about {smooth_total} after Shade Smooth (right-click > Shade Smooth or Shade Auto Smooth)")


def _too_heavy(name, corners, rigid_names=(), meshes=()):
    note = (f" (the game draws {', '.join(rigid_names)} rigidly, so they cannot take it)"
            if rigid_names else "")
    flat = flat_shading_note(meshes)
    flat = f". {flat}" if flat else ""
    return ValueError(
        f"{name} has {corners} face corners; one part holds {MAX_PART_CORNERS} and no other part of its "
        f"group has room for the rest{note} - reduce it to about {MAX_PART_CORNERS - SPILL_MARGIN} face "
        f"corners ({100 * (MAX_PART_CORNERS - SPILL_MARGIN) // max(corners, 1)}% of now){flat}")


# A mesh with at least this share of its weight on one bone rides that bone -
# an accessory (Leon's RE8 grenades, magazines, radio: 0.53-0.57), not cloth
# that bends with the body (his RE8 shirt: 0.17).
ACCESSORY_MIN_SHARE = 0.5


def _main_bone(objs):
    """(the bone `objs` are weighted to most, its share of their weight)."""
    totals = {}
    for obj in objs:
        names = {g.index: g.name for g in obj.vertex_groups}
        for v in obj.data.vertices:
            for g in v.groups:
                if g.weight > 0 and g.group in names:
                    totals[names[g.group]] = totals.get(names[g.group], 0.0) + g.weight
    if not totals:
        return None, 0.0
    bone, weight = max(totals.items(), key=lambda kv: kv[1])
    return bone, weight / sum(totals.values())


def _hold_by_one_bone(obj, bone):
    for g in list(obj.vertex_groups):
        if g.name != bone:
            obj.vertex_groups.remove(g)
    group = obj.vertex_groups.get(bone) or obj.vertex_groups.new(name=bone)
    group.add(range(len(obj.data.vertices)), 1.0, "REPLACE")


def ungroup_accessories(assembly, visible_only=False):
    """"Don't group meshes by vertex format" for RE4 UHD: a part past the
    corner limit hands whole accessory meshes (see ACCESSORY_MIN_SHARE),
    largest first, to the free parts of its group the game draws rigidly
    (see drawn_rigidly), each held by the one bone they ride most, until it
    fits. In MT Framework games the option gives each mesh its own vertex
    count; a RE4 .bin has one count for the whole part, so the RE4 way to
    stop meshes adding up is to put them in different parts. Leon's RE8 body
    (pl08) fit with no Decimate this way - grenades and magazines in
    pl08_006, the radio in pl08_012 - and played fine in game.
    Returns [(mesh names, to part, bone, corners)]."""
    from .replace import HIDDEN_PROPERTY
    alternates = _alt_collection_objects(assembly)
    assets = [a for a in assembly_assets(assembly) if a not in alternates and asset_meshes(a)]
    moved = []

    def free(a):
        shown = any(m.visible_get() for m in asset_meshes(a))
        return bool(a.get(HIDDEN_PROPERTY)) or (visible_only and not shown)

    taken = set()
    for asset in assets:
        if asset.get(HIDDEN_PROPERTY) or drawn_rigidly(asset):
            continue
        meshes = asset_meshes(asset)
        if visible_only and any(m.visible_get() for m in meshes):
            meshes = [m for m in meshes if m.visible_get()]
        counts = {m.name: estimate_corners(m.data) for m in meshes}
        if sum(counts.values()) <= MAX_PART_CORNERS:
            continue
        group = [a for a in assets if a is not asset and a.get(GROUP_PROPERTY) == asset.get(GROUP_PROPERTY)]
        targets = sorted((a for a in group if a.name not in taken and drawn_rigidly(a) and free(a)),
                         key=entry_number)
        candidates = sorted((m for m in meshes if _main_bone([m])[1] >= ACCESSORY_MIN_SHARE),
                            key=lambda m: -counts[m.name])
        for target in targets:
            if sum(counts.values()) <= MAX_PART_CORNERS or not candidates:
                break
            load, room = [], MAX_PART_CORNERS - SPILL_MARGIN
            for m in list(candidates):
                if sum(counts.values()) - sum(counts[x.name] for x in load) <= MAX_PART_CORNERS:
                    break
                if counts[m.name] <= room:
                    load.append(m)
                    room -= counts[m.name]
                    candidates.remove(m)
            if not load:
                continue
            bone, _share = _main_bone(load)
            names = [m.name for m in load]
            corners = sum(counts.pop(n) for n in names)
            for m in load:
                _hold_by_one_bone(m, bone)
            piece = load[0]
            if len(load) > 1:
                with bpy.context.temp_override(active_object=piece, object=piece, selected_objects=load,
                                               selected_editable_objects=load):
                    bpy.ops.object.join()
            _add_piece_to_part(piece, target, replaces=True)
            taken.add(target.name)
            moved.append((names, target.name, bone, corners))
    return moved


def spill_oversized_parts(assembly, visible_only=False):
    """Split parts edited past the format's corner limit across the other
    parts of their group, whole islands at a time - what the Simple view
    does for its group objects, for a part replaced or edited directly.

    The model replaced into Ada's body part (pl16_000) had 97857 corners; a
    .bin counts them in 16 bits, but the body group has a second part (010)
    the game draws with it. Islands go to hidden parts of the group first
    (a part "Replace whole group" emptied), then to those with the most
    room. The exporter writes every bone the moved faces are weighted to,
    so the receiving part's own bone table does not limit them.
    With `visible_only` ("Export only visible meshes"), meshes hidden in
    the viewport do not count and a part with none shown counts as empty:
    what moves there takes the place of what it held.
    Returns [(from part, to part, corners)]."""
    import bmesh
    from .replace import HIDDEN_PROPERTY
    alternates = _alt_collection_objects(assembly)
    assets = [a for a in assembly_assets(assembly) if a not in alternates and asset_meshes(a)]
    moved = []
    for asset in assets:
        # After sync_assembly a group object's parts hold their final
        # geometry, within the limit (sync_group splits it that way), so a
        # part over it here was edited directly - wherever it sits.
        if asset.get(HIDDEN_PROPERTY):
            continue
        meshes = asset_meshes(asset)
        if visible_only and any(m.visible_get() for m in meshes):
            meshes = [m for m in meshes if m.visible_get()]
        counts = {m.name: estimate_corners(m.data) for m in meshes}
        if sum(counts.values()) <= MAX_PART_CORNERS:
            continue
        # A part hidden in game is one triangle on one bone, which reads as
        # a rigid attachment: hidden parts are the first place to go, not
        # left out (Leon's body replaced whole found "none" to spill into).
        group = [a for a in assets if a is not asset and a.get(GROUP_PROPERTY) == asset.get(GROUP_PROPERTY)]
        rigid = [a for a in group if drawn_rigidly(a)]
        siblings = [a for a in group if a not in rigid and
                    (a.get(HIDDEN_PROPERTY) or not is_rigid_attachment(a))]

        def empty(a):
            shown = any(m.visible_get() for m in asset_meshes(a))
            return a.get(HIDDEN_PROPERTY) or (visible_only and not shown)

        def free(a):
            if empty(a):
                return MAX_PART_CORNERS - SPILL_MARGIN
            return MAX_PART_CORNERS - SPILL_MARGIN - sum(estimate_corners(m.data) for m in asset_meshes(a))
        space = {a.name: free(a) for a in siblings}
        order = sorted(siblings, key=lambda a: (not empty(a), -space[a.name]))
        total = sum(counts.values())
        # The part's meshes, largest first, give islands away until the part
        # fits: a model made of several meshes (Leon's body: holster, shirt,
        # radio...) can be over the limit with its largest mesh gone.
        for src in sorted(meshes, key=lambda m: -counts[m.name]):
            if sum(counts.values()) <= MAX_PART_CORNERS:
                break
            me = src.data
            room = max(0, MAX_PART_CORNERS - SPILL_MARGIN - (sum(counts.values()) - counts[src.name]))
            islands = sorted(_fitting_islands(me, range(len(me.polygons))), key=lambda ic: -ic[1])
            keep_total, spill = 0, []
            for isl, c in islands:
                if keep_total + c <= room:
                    keep_total += c
                else:
                    spill.append((isl, c))
            plan = {}
            for isl, c in spill:
                target = next((a for a in order if space[a.name] >= c), None)
                if target is None:
                    raise _too_heavy(asset.name, total, [a.name for a in rigid], meshes)
                space[target.name] -= c
                entry = plan.setdefault(target.name, [target, [], 0])
                entry[1].extend(isl)
                entry[2] += c
            # Every target's faces are cut against the source as it is now, so
            # indices must not shift between cuts: move all at once, per target,
            # from a source that still has them all.
            all_moved = {f for _t, faces, _c in plan.values() for f in faces}
            pieces = []
            for target, faces, c in plan.values():
                pieces.append((_cut_piece(src, set(faces), bmesh), target, bool(empty(target))))
                moved.append((asset.name, target.name, c))
            _delete_faces(src, all_moved, bmesh)
            for piece, target, replaces in pieces:
                _add_piece_to_part(piece, target, replaces)
            counts[src.name] = keep_total
    return moved


def _delete_faces(obj, faces, bmesh, keep_instead=False):
    """Delete `faces` (or every other face) of mesh object `obj`, and the
    vertices left with no face."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    doomed = [f for f in bm.faces if (f.index in faces) != keep_instead]
    bmesh.ops.delete(bm, geom=doomed, context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bm.to_mesh(obj.data)
    bm.free()


def _cut_piece(src, faces, bmesh):
    """A copy of mesh object `src` holding only `faces`."""
    piece = src.copy()
    piece.data = src.data.copy()
    for col in src.users_collection:
        col.objects.link(piece)
    _delete_faces(piece, faces, bmesh, keep_instead=True)
    return piece


def _add_piece_to_part(piece, target, replaces=False):
    """Make mesh object `piece` part of `target`'s mesh, weights and
    materials kept; with `replaces` (the part was hidden) the piece becomes
    the part's whole mesh and the part is shown."""
    from .replace import HIDDEN_PROPERTY
    meshes = asset_meshes(target)
    receiver = next((m for m in meshes if m.get("cie.bone_ids")), meshes[0])
    if replaces or target.get(HIDDEN_PROPERTY):
        for extra in meshes:
            if extra is not receiver:
                extra.hide_set(True)
        # Only the invisible placeholder triangle lives there: the piece
        # becomes the part's whole mesh.
        old = receiver.data
        copy_part_properties_data(old, piece.data)
        # The piece's mesh carries its own vertex group names and weights;
        # clearing the groups after the swap would wipe them.
        receiver.data = piece.data
        present = {g.name for g in receiver.vertex_groups}
        for g in piece.vertex_groups:
            if g.name not in present:
                receiver.vertex_groups.new(name=g.name)
        receiver.hide_set(False)
        if HIDDEN_PROPERTY in target:
            del target[HIDDEN_PROPERTY]
        bpy.data.objects.remove(piece)
        return
    # join keeps world positions; both pieces already follow the same armature.
    with bpy.context.temp_override(active_object=receiver, object=receiver,
                                   selected_objects=[receiver, piece],
                                   selected_editable_objects=[receiver, piece]):
        bpy.ops.object.join()


def sync_group(gobj, as_empty=False):
    """Write a group object back into the parts it stands for. Parts whose
    share did not change are left untouched; a part left with no faces is
    hidden in game. With `as_empty` the object counts as holding nothing
    ("Export only visible meshes" and the object hidden) without its own
    geometry being touched. Returns the parts that changed."""
    import json
    from .replace import HIDDEN_PROPERTY, fit_weights, hide_part
    parts = group_object_parts(gobj)
    if as_empty:
        partition = {i: [] for i in range(len(parts))}
        gobj[GROUP_FINGERPRINT_PROPERTY] = ""        # resync from the object once shown again
    else:
        if mesh_signature(gobj) == gobj.get(GROUP_FINGERPRINT_PROPERTY):
            return []
        partition = _partition(gobj, len(parts), {i for i, p in enumerate(parts) if not drawn_rigidly(p)})
    signatures = json.loads(gobj.get(PART_SIGNATURES_PROPERTY, "[]"))
    changed = []
    names = [g.name for g in gobj.vertex_groups]
    for i, part in enumerate(parts):
        faces = partition[i]
        if not faces:
            if not part.get(HIDDEN_PROPERTY):
                hide_part(part)
                changed.append(part)
            continue
        meshes = asset_meshes(part)
        target = meshes[0]
        new_me = _split_out(gobj, faces, target)
        probe = bpy.data.objects.new("albam-signature-probe", new_me)
        for name in names:
            probe.vertex_groups.new(name=name)
        signature = mesh_signature(probe, new_me)
        bpy.data.objects.remove(probe)
        if i < len(signatures) and signature == signatures[i] and not part.get(HIDDEN_PROPERTY):
            bpy.data.meshes.remove(new_me)
            continue
        old = target.data
        copy_part_properties_data(old, new_me)
        if old.shape_keys:
            print(f"[re4uhd] {part.name}: edited in {gobj.name}, its shape keys are not kept")
        # Clear the groups while the old mesh is still there: clearing an
        # object's vertex groups also clears the weights of the mesh it holds.
        target.vertex_groups.clear()
        target.data = new_me
        for name in names:
            target.vertex_groups.new(name=name)
        for extra in meshes[1:]:
            bpy.data.objects.remove(extra)
        if HIDDEN_PROPERTY in part:
            del part[HIDDEN_PROPERTY]
        fit_weights(asset_meshes(part))
        changed.append(part)
    if gobj.get(GROUP_OBJECT_PROPERTY) == "hands" and any(p.get(HIDDEN_PROPERTY) for p in parts):
        # The game swaps hand meshes by pose; once the visible hands are gone
        # the other poses must go too, or they would pop back in.
        for name in gobj.get(ALTERNATES_PROPERTY, []):
            alt = bpy.data.objects.get(name)
            if alt is not None and not alt.get(HIDDEN_PROPERTY):
                hide_part(alt)
                changed.append(alt)
    gobj[PART_SIGNATURES_PROPERTY] = json.dumps(
        [mesh_signature(asset_meshes(p)[0]) if not p.get(HIDDEN_PROPERTY) else "" for p in parts])
    if not as_empty:
        gobj[GROUP_FINGERPRINT_PROPERTY] = mesh_signature(gobj)
    return changed


def copy_part_properties_data(src_mesh, dst_mesh):
    src = src_mesh.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
    dst = dst_mesh.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
    for name in getattr(type(src), "__annotations__", {}):
        try:
            setattr(dst, name, getattr(src, name))
        except (AttributeError, TypeError):
            pass


def sync_assembly(assembly, visible_only=False):
    """Sync every group object of a character; returns the changed parts.
    With `visible_only`, a group object hidden in the viewport is exported
    as nothing (its parts hidden in game)."""
    changed = []
    for gobj in group_objects(assembly):
        if worked_on_part_by_part(gobj):
            continue
        changed += sync_group(gobj, as_empty=visible_only and not gobj.visible_get())
    return changed


def worked_on_part_by_part(gobj):
    """True when the group object is hidden and one of its parts is shown:
    the modder put the group object away to edit the game's parts directly
    (a model replaced into pl16_000, say). Its parts are then exported as
    they are - syncing would write the untouched group object over them,
    and "Export only visible meshes" would hide the whole group in game."""
    if gobj.visible_get():
        return False
    return any(m.visible_get() for p in group_object_parts(gobj) for m in asset_meshes(p))


def parts_behind_group_objects(assembly):
    """Every part a group object stands for, alternate hand poses included -
    hidden in the viewport by design, so never judged by their visibility.
    Parts of a group worked on part by part stand for themselves."""
    names = set()
    for gobj in group_objects(assembly):
        if not worked_on_part_by_part(gobj):
            names.update(gobj.get(PARTS_PROPERTY, []))
        names.update(gobj.get(ALTERNATES_PROPERTY, []))
    return names


# --------------------------------------------------------------- operators
def _selected_root(context):
    vfs = context.scene.albam.vfs
    if not vfs.file_list or vfs.file_list_selected_index >= len(vfs.file_list):
        return None
    item = vfs.file_list[vfs.file_list_selected_index]
    if not item.is_archive:
        item = vfs.file_list[item.tree_node_ancestors[0].node_id]
    return item


@blender_registry.register_blender_type
class ALBAM_OT_ImportCharacter(bpy.types.Operator):
    """Import every part of the selected RE4 UHD character archive at once,
    grouped into Head & hair, Body, Hands and Accessories"""
    bl_idname = "albam.import_character"
    bl_label = "Import whole character"

    simple: bpy.props.BoolProperty(  # noqa: F821
        name="Simple view (Head / Body / Hands)", default=True,
        description="Show the character as one object per group - Head (head + face + hair), "
                    "Body, Hands - like a Revelations 2 character; the game's parts are handled "
                    "on export")

    @classmethod
    def poll(cls, context):
        root = _selected_root(context)
        kind = root.display_name.lower().split(".")[1:2] if root else []
        return bool(root and root.app_id == APP_ID and kind in (["udas"], ["evd"]))

    def execute(self, context):
        note = ""
        try:
            root, char_id = _cutscene_root(context, _selected_root(context))
            if root is not None:
                note = (f" - imported the cutscene model ({root.display_name}); "
                        f"Export Character ARC also updates gameplay")
            else:
                root = _selected_root(context)
            assembly, by_group = import_character(context, root, char_id=char_id)
            simple = build_group_objects(context, assembly) if self.simple else []
        except Exception:
            handle_operator_exception(self, "Import whole character failed")
            return {"CANCELLED"}
        if simple:
            self.report({"INFO"}, f"Imported {assembly.name}: " + ", ".join(o.name for o in simple) + note)
        else:
            counts = ", ".join(f"{GROUP_LABELS[k]} {len(v)}" for k, v in by_group.items() if v)
            self.report({"INFO"}, f"Imported {assembly.name}: {counts}{note}")
        return {"FINISHED"}


def _cutscene_root(context, root):
    """The VFS root of the cutscene model to import instead of `root` (see
    cutscene_source_for), mounted from the same install folder, and its
    character - or (None, None). The installed file, like any import: Export
    Character ARC reads the originals from Fluffy's backup by itself."""
    import os
    from .chararc import bio4_relative
    bio4, rel = bio4_relative(root.absolute_path or "")
    found = cutscene_source_for(rel) if bio4 else None
    if not found:
        return None, None
    base = os.path.join(bio4, *found[1].split("/"))
    path = next((p for p in (base + ".lfs", base) if os.path.isfile(p)), None)
    if path is None:
        return None, None
    vfs = context.scene.albam.vfs
    mounted = vfs.add_real_file(APP_ID, path)
    vfs.file_list_selected_index = vfs.file_list.find(mounted.name)
    return mounted, found[2]


def _group_items(self, context):
    return [(key, label, "") for key, label in GROUPS]


@blender_registry.register_blender_type
class ALBAM_OT_EditCharacterGroup(bpy.types.Operator):
    """Select every mesh of one group of the active character (e.g. head,
    face and hair) and enter Edit Mode on all of them together"""
    bl_idname = "albam.edit_character_group"
    bl_label = "Edit group together"
    bl_options = {"REGISTER", "UNDO"}

    group: bpy.props.EnumProperty(name="Group", items=_group_items)  # noqa: F821
    enter_edit_mode: bpy.props.BoolProperty(name="Enter Edit Mode", default=True)  # noqa: F821

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return bool(obj and assembly_of(obj)) or any(c.get(ASSEMBLY_PROPERTY) for c in bpy.data.collections)

    def execute(self, context):
        obj = context.active_object
        assembly = assembly_of(obj) if obj else None
        if assembly is None:
            assembly = next(c for c in bpy.data.collections if c.get(ASSEMBLY_PROPERTY))
        meshes = [m for a in assembly_assets(assembly) if a.get(GROUP_PROPERTY) == self.group
                  for m in asset_meshes(a) if m.visible_get()]
        if not meshes:
            self.report({"WARNING"}, f"No visible meshes in {GROUP_LABELS[self.group]}")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in context.selected_objects:
            o.select_set(False)
        for m in meshes:
            m.select_set(True)
        context.view_layer.objects.active = meshes[0]
        if self.enter_edit_mode:
            bpy.ops.object.mode_set(mode="EDIT")
        self.report({"INFO"}, f"{GROUP_LABELS[self.group]}: {len(meshes)} meshes")
        return {"FINISHED"}


def copy_part_properties(src_obj, dst_obj):
    """Give `dst_obj` what the exporter reads off a part's mesh: the
    object-level bone table record ("cie.bone_ids", parents, offsets, bone
    pairs, symmetry - BONE_*_PROPERTY in mesh.py) and the mesh-level header
    values (vertex scale, .tpl, slot count...).

    Without the bone table record the exporter writes only the bones a mesh
    is weighted to; for a character's main part that dropped 83 of its 119
    bones - the face and helper bones nothing on the body is weighted to -
    and the game crashed on a skeleton missing bones it animates. A mesh
    from elsewhere also carries none of the header values.
    """
    for key in list(src_obj.keys()):
        if key.startswith("cie.") and key not in dst_obj.keys():
            value = src_obj[key]
            dst_obj[key] = list(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
    src = src_obj.data.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
    dst = dst_obj.data.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
    if dst_obj.data is not src_obj.data:
        for name in getattr(type(src), "__annotations__", {}):
            try:
                setattr(dst, name, getattr(src, name))
            except (AttributeError, TypeError):
                pass


def attach_mesh_to_part(new_obj, part_mesh):
    """Make a mesh the user made part of an imported character part: parented
    to the part's asset, deformed by the shared armature, rigidly weighted to
    the bone the part leans on most when it has no weights of its own, and
    given the part's first material when it has none. Exported with the part
    from then on."""
    asset = part_mesh.parent
    if asset is None or not asset.get(GROUP_PROPERTY):
        raise ValueError(f"{part_mesh.name} is not a part of an imported character")
    copy_part_properties(part_mesh, new_obj)
    arm_mod = next((m for m in part_mesh.modifiers if m.type == "ARMATURE"), None)
    world = new_obj.matrix_world.copy()
    new_obj.parent = asset
    new_obj.matrix_world = world
    for col in list(new_obj.users_collection):
        col.objects.unlink(new_obj)
    for col in part_mesh.users_collection:
        col.objects.link(new_obj)
    if arm_mod and not any(m.type == "ARMATURE" for m in new_obj.modifiers):
        mod = new_obj.modifiers.new("Armature", "ARMATURE")
        mod.object = arm_mod.object
        mod.use_vertex_groups = True
    if not new_obj.vertex_groups:
        totals = {}
        for v in part_mesh.data.vertices:
            for g in v.groups:
                name = part_mesh.vertex_groups[g.group].name
                totals[name] = totals.get(name, 0.0) + g.weight
        if totals:
            bone = max(totals, key=totals.get)
            vg = new_obj.vertex_groups.new(name=bone)
            vg.add(list(range(len(new_obj.data.vertices))), 1.0, "REPLACE")
    if not new_obj.data.materials and part_mesh.data.materials:
        new_obj.data.materials.append(part_mesh.data.materials[0])
    return asset


@blender_registry.register_blender_type
class ALBAM_OT_AttachMeshToPart(bpy.types.Operator):
    """Attach the selected new mesh to the active character part (select the
    new mesh, then the part last): it follows the part's armature, takes a
    material and a bone weight if it has none, and is exported with the part"""
    bl_idname = "albam.attach_mesh_to_part"
    bl_label = "Attach mesh to part"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        part = context.active_object
        others = [o for o in context.selected_objects if o is not part and o.type == "MESH"]
        is_part = bool(part and part.type == "MESH" and part.parent and part.parent.get(GROUP_PROPERTY))
        return bool(part and (is_part or part.get(GROUP_OBJECT_PROPERTY)) and others)

    def execute(self, context):
        part = context.active_object
        new_objs = [o for o in context.selected_objects if o is not part and o.type == "MESH"]
        try:
            if part.get(GROUP_OBJECT_PROPERTY):
                from .replace import attach_to_group_object
                attach_to_group_object(new_objs, part)
                target = part.name
            else:
                for obj in new_objs:
                    attach_mesh_to_part(obj, part)
                target = part.parent.name
        except Exception:
            handle_operator_exception(self, "Attach mesh failed")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Attached {', '.join(o.name for o in new_objs)} to {target}")
        return {"FINISHED"}


@blender_registry.register_blender_type
class ALBAM_PT_RE4Character(bpy.types.Panel):
    bl_category = "Albam [Beta]"
    bl_idname = "ALBAM_PT_RE4Character"
    bl_label = "RE4 UHD Character"
    bl_region_type = "UI"
    bl_space_type = "VIEW_3D"

    @classmethod
    def poll(cls, context):
        return context.scene.albam.apps.app_selected == APP_ID

    def draw(self, context):
        layout = self.layout
        layout.operator("albam.import_character", icon="ARMATURE_DATA")
        box = layout.box()
        box.label(text="Select your mesh, then Head / Body / Hands last:")
        col = box.column(align=True)
        col.operator("albam.replace_part", text="Replace with selection", icon="FILE_REFRESH")
        col.operator("albam.attach_mesh_to_part", text="Add selection to it", icon="LINKED")
        col.operator("albam.autoset_tex_params", text="Autoset texture params (RE4)", icon="MATERIAL")
        layout.operator("albam.export_character_arc", icon="OUTLINER_OB_ARMATURE")
        adv = layout.box()
        adv.label(text="Advanced (game parts):", icon="TOOL_SETTINGS")
        row = adv.row(align=True)
        for key, label in GROUPS:
            op = row.operator("albam.edit_character_group", text=label)
            op.group = key
        col = adv.column(align=True)
        col.operator("albam.hide_part", icon="HIDE_ON")
        col.operator("albam.fit_weights", icon="MOD_VERTEX_WEIGHT")
