"""Replacing an RE4 UHD character's model with one of your own (FBX, XPS...).

The game reads bones by number ("0", "4", "26" - the vertex group names an
imported part carries), at most three per vertex, and no shipped model uses
more than 255 distinct weight combinations per part. A model from elsewhere
has its own bone names, four or more influences and smooth weights, and its
materials are Principled BSDF rather than the RE4UHD shader the exporter
reads textures from. This module bridges all of that:

- transfer_weights: weights from the original character, by surface
  proximity (the new model only has to be placed and scaled like it);
- fit_weights: at most 3 bones per vertex and at most 255 combinations,
  coarsening the weight steps only as much as needed;
- convert_materials: Principled materials turned into RE4UHD ones that
  inherit an original material's settings, with the images rewired;
- hide_part: a part you are not replacing collapsed to nothing (the format
  has no empty part);
- replace_part: all of the above in one go.
"""
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform

from ...registry import blender_registry
from ...blender_ui.error_handling import handle_operator_exception
from .assembly import GROUP_PROPERTY, asset_meshes, assembly_assets, assembly_of

APP_ID = "re4uhd"
MAX_INFLUENCES = 3
MAX_WEIGHT_MAPS = 255
MAX_CORNERS = 0xFFFF
HIDDEN_PROPERTY = "cie.hidden"
RE4_SHADER_PREFIX = "RE4UHD shader"
# The RE4UHD shader inputs the exporter reads each texture slot from (see
# mesh._TEXTURE_SLOT_INPUTS), and what feeds them in a Principled material.
SLOT_INPUTS = ("Diffuse BM", "Normal NM", "Alpha BM", "Special Specular MM")
QUANTIZE_STEPS = (1, 2, 4, 5, 10, 20, 25, 34, 50, 100)


# --------------------------------------------------------------- weights
def _world_mesh(obj):
    """(vertices in world space, triangles as vertex index triples)."""
    me = obj.data
    me.calc_loop_triangles()
    mw = obj.matrix_world
    verts = [mw @ v.co for v in me.vertices]
    tris = [tuple(t.vertices) for t in me.loop_triangles]
    return verts, tris


def transfer_weights(target, sources, max_influences=MAX_INFLUENCES):
    """Give `target` the bone weights of the nearest surface of `sources`
    (original character meshes, in their rest pose). Its own vertex groups
    are replaced. Returns how many vertices were weighted."""
    verts, tris, weights = [], [], []
    for src in sources:
        sv, st = _world_mesh(src)
        names = {g.index: g.name for g in src.vertex_groups}
        base = len(verts)
        verts.extend(sv)
        tris.extend(tuple(base + i for i in t) for t in st)
        for v in src.data.vertices:
            weights.append({names[g.group]: g.weight for g in v.groups
                            if g.weight > 0 and names.get(g.group, "").isdigit()})
    if not tris:
        raise ValueError("the source meshes have no faces to take weights from")
    tree = BVHTree.FromPolygons(verts, tris)
    unit = (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))

    for group in list(target.vertex_groups):
        target.vertex_groups.remove(group)
    groups = {}
    mw = target.matrix_world
    done = 0
    for v in target.data.vertices:
        co = mw @ v.co
        location, _normal, index, _dist = tree.find_nearest(co)
        if index is None:
            continue
        a, b, c = tris[index]
        bary = barycentric_transform(location, verts[a], verts[b], verts[c], *unit)
        coeffs = [max(0.0, bary.x), max(0.0, bary.y), max(0.0, bary.z)]
        total = sum(coeffs) or 1.0
        blended = {}
        for vi, k in zip((a, b, c), coeffs):
            for bone, w in weights[vi].items():
                blended[bone] = blended.get(bone, 0.0) + w * k / total
        top = sorted(blended.items(), key=lambda kv: -kv[1])[:max_influences]
        norm = sum(w for _b, w in top) or 1.0
        for bone, w in top:
            if bone not in groups:
                groups[bone] = target.vertex_groups.new(name=bone)
            groups[bone].add([v.index], w / norm, "REPLACE")
        done += 1
    return done


def _vertex_influences(obj):
    """Per vertex [(weight, bone name)] for groups named by a bone id."""
    names = {g.index: g.name for g in obj.vertex_groups}
    out = []
    for v in obj.data.vertices:
        out.append(sorted(((g.weight, names[g.group]) for g in v.groups
                           if g.weight > 0 and names.get(g.group, "").isdigit()), reverse=True))
    return out


def _quantize(influences, step, max_influences):
    top = influences[:max_influences]
    total = sum(w for w, _b in top)
    if not total:
        return ()
    q = [(round(w / total * 100 / step) * step, b) for w, b in top]
    q = [(p, b) for p, b in q if p > 0] or [(100, top[0][1])]
    diff = 100 - sum(p for p, _b in q)
    q[0] = (q[0][0] + diff, q[0][1])
    # The exporter orders a vertex's bones by weight, ties by bone id, both
    # descending (mesh._weight_key) - and a weight map's identity in the file
    # includes that order, so the count here must use it too.
    return tuple((b, p) for p, b in sorted(q, key=lambda pb: (-pb[0], -int(pb[1]))))


def count_weight_maps(objs, step=1, max_influences=MAX_INFLUENCES):
    keys = set()
    for obj in objs:
        for infl in _vertex_influences(obj):
            keys.add(_quantize(infl, step, max_influences))
    return len(keys)


def fit_weights(objs, max_maps=MAX_WEIGHT_MAPS, max_influences=MAX_INFLUENCES):
    """Rewrite the weights of `objs` (the meshes of one part) to at most
    `max_influences` bones per vertex and at most `max_maps` distinct
    combinations, using the finest weight step that fits. Returns
    (step in percent, combinations, influences per vertex)."""
    per_obj = [(obj, _vertex_influences(obj)) for obj in objs]
    for influences_cap in range(max_influences, 0, -1):
        for step in QUANTIZE_STEPS:
            keys = {_quantize(infl, step, influences_cap) for _o, infls in per_obj for infl in infls}
            if len(keys) <= max_maps:
                for obj, infls in per_obj:
                    groups = {g.name: g for g in obj.vertex_groups}
                    for v, infl in zip(obj.data.vertices, infls):
                        quantized = _quantize(infl, step, influences_cap)
                        for g in list(v.groups):
                            obj.vertex_groups[g.group].remove([v.index])
                        for bone, percent in quantized:
                            groups[bone].add([v.index], percent / 100.0, "REPLACE")
                return step, len(keys), influences_cap
    raise ValueError("could not fit the weights in the game's budget")


# --------------------------------------------------------------- materials
def is_re4_material(mat):
    return bool(mat and mat.node_tree and any(
        n.type == "GROUP" and n.node_tree and n.node_tree.name.startswith(RE4_SHADER_PREFIX)
        for n in mat.node_tree.nodes))


def _linked_image(socket, depth=0):
    """The image feeding a socket, through Normal Map / color nodes."""
    if socket is None or depth > 4:
        return None
    for link in socket.links:
        node = link.from_node
        if getattr(node, "image", None) is not None:
            return node.image
        for name in ("Color", "Image", "Base Color"):
            if name in node.inputs:
                found = _linked_image(node.inputs[name], depth + 1)
                if found:
                    return found
    return None


def material_images(mat):
    """{RE4 slot input: image} found in a non-RE4 material."""
    found = dict.fromkeys(SLOT_INPUTS)
    if not (mat and mat.node_tree):
        return found
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        found["Diffuse BM"] = _linked_image(bsdf.inputs.get("Base Color"))
        found["Normal NM"] = _linked_image(bsdf.inputs.get("Normal"))
        alpha = bsdf.inputs.get("Alpha")
        if alpha is not None and alpha.links:
            found["Alpha BM"] = _linked_image(alpha)
        for name in ("Specular IOR Level", "Specular", "Specular Tint"):
            if name in bsdf.inputs and bsdf.inputs[name].links:
                found["Special Specular MM"] = _linked_image(bsdf.inputs[name])
                break
    if found["Diffuse BM"] is None:
        images = [n.image for n in mat.node_tree.nodes if getattr(n, "image", None) is not None]
        if images:
            found["Diffuse BM"] = images[0]
    return found


def _shader_group(mat):
    return next(n for n in mat.node_tree.nodes if n.type == "GROUP" and n.node_tree and
                n.node_tree.name.startswith(RE4_SHADER_PREFIX))


def rewire(mat, images):
    """Bind `images` ({slot input: image or None}) to an RE4 material's
    shader group; a slot given None is emptied."""
    group = _shader_group(mat)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    for i, input_name in enumerate(SLOT_INPUTS):
        if input_name not in group.inputs:
            continue
        socket = group.inputs[input_name]
        image = images.get(input_name)
        tex_node = next((lk.from_node for lk in socket.links if hasattr(lk.from_node, "image")), None)
        if image is None:
            for lk in list(socket.links):
                links.remove(lk)
            continue
        if tex_node is None:
            tex_node = nodes.new("ShaderNodeTexImage")
            tex_node.location = (group.location.x - 400, group.location.y - 260 * i)
            links.new(tex_node.outputs["Color"], socket)
        tex_node.image = image
        if input_name != "Diffuse BM":
            try:
                image.colorspace_settings.name = "Non-Color"
            except TypeError:
                pass


def convert_materials(obj, template):
    """Turn every non-RE4 material of `obj` into a copy of `template` (an
    imported RE4 material, which carries the shader settings and texture
    slot kinds) with the object's own images wired in. Returns how many."""
    converted = 0
    for slot in obj.material_slots:
        mat = slot.material
        if is_re4_material(mat):
            continue
        images = material_images(mat)
        new = template.copy()
        new.name = f"{mat.name if mat else obj.name} (RE4)"
        rewire(new, images)
        slot.material = new
        converted += 1
    if not obj.material_slots:
        obj.data.materials.append(template)
    return converted


# --------------------------------------------------------------- parts
def _copy_mesh_properties(src_mesh, dst_mesh):
    src = src_mesh.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
    dst = dst_mesh.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
    for name in getattr(type(src), "__annotations__", {}):
        try:
            setattr(dst, name, getattr(src, name))
        except (AttributeError, TypeError):
            pass


def hide_part(asset):
    """Collapse a part to a single zero-area triangle pinned to one bone:
    nothing is drawn, and the entry stays where the game expects it."""
    meshes = asset_meshes(asset)
    if not meshes:
        raise ValueError(f"{asset.name} has no mesh")
    keep, extra = meshes[0], meshes[1:]
    bone = next((g.name for g in keep.vertex_groups if g.name.isdigit()), "0")
    old = keep.data
    new = bpy.data.meshes.new(old.name + ".hidden")
    new.from_pydata([(0.0, 0.0, 0.0)] * 3, [], [(0, 1, 2)])
    new.uv_layers.new(name="uv")
    if old.materials:
        new.materials.append(old.materials[0])
    _copy_mesh_properties(old, new)
    keep.data = new
    for g in list(keep.vertex_groups):
        keep.vertex_groups.remove(g)
    keep.vertex_groups.new(name=bone).add([0, 1, 2], 1.0, "REPLACE")
    for obj in extra:
        bpy.data.objects.remove(obj)
    keep.hide_set(True)
    asset[HIDDEN_PROPERTY] = True
    return keep


from contextlib import contextmanager  # noqa: E402


@contextmanager
def temporarily_hidden(asset):
    """Export-time hiding that leaves the scene as it was: each mesh of the
    part holds the invisible triangle hide_part writes while the block runs,
    and gets its own data and vertex groups back afterwards."""
    saved = []
    try:
        for i, obj in enumerate(asset_meshes(asset)):
            bone = next((g.name for g in obj.vertex_groups if g.name.isdigit()), "0")
            saved.append((obj, obj.data, [g.name for g in obj.vertex_groups]))
            tri = bpy.data.meshes.new(obj.data.name + ".export-hidden")
            if i == 0:
                tri.from_pydata([(0.0, 0.0, 0.0)] * 3, [], [(0, 1, 2)])
                tri.uv_layers.new(name="uv")
            if obj.data.materials:
                tri.materials.append(obj.data.materials[0])
            _copy_mesh_properties(obj.data, tri)
            obj.data = tri
            obj.vertex_groups.clear()
            obj.vertex_groups.new(name=bone).add(list(range(len(tri.vertices))), 1.0, "REPLACE")
        yield
    finally:
        for obj, data, names in saved:
            tri = obj.data
            # The mesh carries its own vertex group names and weights back;
            # clearing the groups once it is held again would wipe them.
            obj.data = data
            present = {g.name for g in obj.vertex_groups}
            for name in names:
                if name not in present:
                    obj.vertex_groups.new(name=name)
            bpy.data.meshes.remove(tri)


def corner_estimate(objs):
    """An upper bound of the face corners the exporter will write."""
    return sum(len(o.data.loops) for o in objs)


def group_parts(part_asset, groups=None):
    """Every part asset of the same character in `groups` (default: the
    part's own group), alternate hand poses included."""
    assembly = assembly_of(part_asset)
    if assembly is None:
        return [part_asset]
    wanted = set(groups) if groups else {part_asset.get(GROUP_PROPERTY)}
    return [a for a in assembly_assets(assembly) if a.get(GROUP_PROPERTY) in wanted]


def replace_part(new_objs, part_asset, sources=None, transfer=True, convert=True, fit=True,
                 whole_group=False, extra_groups=()):
    """Make `new_objs` the model of `part_asset`: weights transferred from the
    original character, materials converted, the part's original meshes
    removed, weights fitted to the game's budget.

    With `whole_group`, the new model stands for the whole group the part is
    in (Leon's head, face and hair; or the body), plus any `extra_groups`
    ("hands" for a body that has its own hands): it goes into `part_asset`
    and every other part of those groups is hidden. Weights still
    come from all of the original surfaces, so a new head takes the facial
    bones from the original face. Returns a report dict."""
    from .assembly import attach_mesh_to_part
    hide_after = []
    if whole_group:
        # The part the user picked receives the model (its material is the
        # template, so picking the head rather than the hair keeps hair
        # transparency settings off a head); the rest of the group goes.
        parts = group_parts(part_asset, [part_asset.get(GROUP_PROPERTY), *extra_groups])
        hide_after = [p for p in parts if p is not part_asset and not p.get(HIDDEN_PROPERTY)]
    originals = asset_meshes(part_asset)
    if not originals:
        raise ValueError(f"{part_asset.name} has no mesh to replace")
    template = next((s.material for s in originals[0].material_slots if s.material), None)
    if sources is None:
        assembly = assembly_of(part_asset)
        sources = [m for a in (assembly_assets(assembly) if assembly else [part_asset])
                   if not a.get(HIDDEN_PROPERTY) for m in asset_meshes(a) if m not in new_objs]
    report = {"part": part_asset.name, "weighted": 0, "materials": 0}
    for obj in new_objs:
        if transfer:
            report["weighted"] += transfer_weights(obj, sources)
        if convert and template is not None:
            report["materials"] += convert_materials(obj, template)
    anchor = originals[0]
    for obj in new_objs:
        # A part imported from another model (Separate Ways Ada's hand put on
        # Mercenaries Ada) carries that model's record - its bone table among
        # it - and attaching keeps a record already there: the part's own
        # must win, or the export refuses the changed skeleton.
        for key in [k for k in obj.keys() if k.startswith("cie.")]:
            del obj[key]
        attach_mesh_to_part(obj, anchor)
    for obj in originals:
        bpy.data.objects.remove(obj)
    part_meshes = asset_meshes(part_asset)
    if fit:
        report["step"], report["weight_maps"], report["influences"] = fit_weights(part_meshes)
    report["corners"] = corner_estimate(part_meshes)
    report["over_corner_limit"] = report["corners"] > MAX_CORNERS
    for other in hide_after:
        hide_part(other)
    report["hidden"] = [p.name for p in hide_after]
    return report


def _all_original_meshes(assembly, exclude=()):
    return [m for a in assembly_assets(assembly) if not a.get(HIDDEN_PROPERTY)
            for m in asset_meshes(a) if m not in exclude]


def _clear_mesh(obj):
    """Empty a group object's mesh, keeping its materials and vertex groups."""
    import bmesh
    bm = bmesh.new()
    bm.to_mesh(obj.data)
    bm.free()


def _join_into(target, objs):
    with bpy.context.temp_override(active_object=target, object=target,
                                   selected_objects=[target, *objs],
                                   selected_editable_objects=[target, *objs]):
        bpy.ops.object.join()


def replace_group_object(new_objs, gobj, transfer=True, convert=True, with_hands=False):
    """Replace what a simple-view group object (Head / Body / Hands) holds
    with `new_objs`: weights from the original character, materials made
    RE4, the old geometry dropped. On export the new model goes into the
    group's main part and every part left empty is hidden (sync_group).
    With `with_hands` (Body only) the Hands object is emptied too."""
    from .assembly import GROUP_OBJECT_PROPERTY, group_objects
    assembly = assembly_of(gobj) or next(c for c in bpy.data.collections if gobj.name in c.objects)
    sources = _all_original_meshes(assembly, exclude=new_objs)
    template = next((s.material for s in gobj.material_slots if is_re4_material(s.material)), None)
    report = {"part": gobj.name, "weighted": 0, "materials": 0}
    for obj in new_objs:
        if transfer:
            report["weighted"] += transfer_weights(obj, sources)
        if convert and template is not None:
            report["materials"] += convert_materials(obj, template)
        world = obj.matrix_world.copy()
        obj.parent = None
        obj.matrix_world = world
        for col in list(obj.users_collection):
            col.objects.unlink(obj)
        for col in gobj.users_collection:
            col.objects.link(obj)
    _clear_mesh(gobj)
    gobj.data.materials.clear()
    _join_into(gobj, new_objs)
    if with_hands and gobj.get(GROUP_OBJECT_PROPERTY) == "body":
        for other in group_objects(assembly):
            if other.get(GROUP_OBJECT_PROPERTY) == "hands":
                _clear_mesh(other)
    report["corners"] = len(gobj.data.loops)
    report["over_corner_limit"] = False
    return report


def attach_to_group_object(new_objs, gobj):
    """Add `new_objs` to a group object (e.g. a hat on the Head), with
    weights from the original character and RE4 materials."""
    assembly = assembly_of(gobj) or next(c for c in bpy.data.collections if gobj.name in c.objects)
    sources = _all_original_meshes(assembly, exclude=new_objs)
    template = next((s.material for s in gobj.material_slots if is_re4_material(s.material)), None)
    for obj in new_objs:
        if not obj.vertex_groups:
            transfer_weights(obj, sources)
        if template is not None:
            convert_materials(obj, template)
    _join_into(gobj, new_objs)


# --------------------------------------------------------------- operators
def _group_object(obj):
    from .assembly import GROUP_OBJECT_PROPERTY
    return obj if obj is not None and obj.get(GROUP_OBJECT_PROPERTY) else None


def _part_of(obj):
    asset = obj.parent if obj and obj.parent and obj.parent.get(GROUP_PROPERTY) else None
    return asset


@blender_registry.register_blender_type
class ALBAM_OT_ReplacePart(bpy.types.Operator):
    """Replace the active character part with the selected mesh(es): weights
    are taken from the original character, materials become RE4 materials,
    and the weights are fitted to the game's limits"""
    bl_idname = "albam.replace_part"
    bl_label = "Replace part with selection"
    bl_options = {"REGISTER", "UNDO"}

    whole_group: bpy.props.BoolProperty(  # noqa: F821
        name="Replace whole group", default=True,
        description="The new model stands for the part's whole group (e.g. head + face + hair): "
                    "it goes into the group's main part and the group's other parts are hidden")
    with_hands: bpy.props.BoolProperty(  # noqa: F821
        name="Body includes hands", default=False,
        description="When replacing the body group, also hide the hand parts (every pose) - "
                    "for a body that has its own hands (they will not do finger poses)")
    transfer: bpy.props.BoolProperty(name="Transfer weights from the original", default=True)  # noqa: F821
    convert: bpy.props.BoolProperty(name="Convert materials to RE4", default=True)  # noqa: F821
    fit: bpy.props.BoolProperty(name="Fit weights to the game's limits", default=True)  # noqa: F821

    @classmethod
    def poll(cls, context):
        part = context.active_object
        others = [o for o in context.selected_objects if o is not part and o.type == "MESH"]
        return bool(part and (_part_of(part) or _group_object(part)) and others)

    def execute(self, context):
        part = context.active_object
        new_objs = [o for o in context.selected_objects if o is not part and o.type == "MESH"]
        try:
            if _group_object(part):
                report = replace_group_object(new_objs, part, transfer=self.transfer,
                                              convert=self.convert, with_hands=self.with_hands)
            else:
                asset = _part_of(part)
                extra = ("hands",) if self.with_hands and asset.get(GROUP_PROPERTY) == "body" else ()
                report = replace_part(new_objs, asset, transfer=self.transfer, convert=self.convert,
                                      fit=self.fit, whole_group=self.whole_group, extra_groups=extra)
        except Exception:
            handle_operator_exception(self, "Replace part failed")
            return {"CANCELLED"}
        msg = (f"{report['part']}: {report.get('weighted', 0)} vertices weighted, "
               f"{report.get('materials', 0)} materials converted")
        if report.get("hidden"):
            msg += f", {len(report['hidden'])} other parts hidden"
        if "weight_maps" in report:
            msg += (f", {report['weight_maps']} weight combinations "
                    f"(step {report['step']}%, {report['influences']} bones/vertex)")
        if report["over_corner_limit"]:
            self.report({"WARNING"}, msg + f"; ~{report['corners']} corners is over the "
                        f"{MAX_CORNERS} a part holds - split the mesh across more parts")
        else:
            self.report({"INFO"}, msg)
        return {"FINISHED"}


@blender_registry.register_blender_type
class ALBAM_OT_HidePart(bpy.types.Operator):
    """Hide the selected character parts in game (each is collapsed to an
    invisible triangle - the format has no empty part)"""
    bl_idname = "albam.hide_part"
    bl_label = "Hide part in game"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return any(_part_of(o) for o in context.selected_objects)

    def execute(self, context):
        parts = {_part_of(o) for o in context.selected_objects if _part_of(o)}
        try:
            for asset in parts:
                hide_part(asset)
        except Exception:
            handle_operator_exception(self, "Hide part failed")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Hidden: {', '.join(sorted(a.name for a in parts))}")
        return {"FINISHED"}


@blender_registry.register_blender_type
class ALBAM_OT_FitWeights(bpy.types.Operator):
    """Fit the active part's weights to the game's limits: at most 3 bones
    per vertex and at most 255 distinct weight combinations"""
    bl_idname = "albam.fit_weights"
    bl_label = "Fit weights to RE4 limits"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(context.active_object and _part_of(context.active_object))

    def execute(self, context):
        asset = _part_of(context.active_object)
        try:
            step, maps, infl = fit_weights(asset_meshes(asset))
        except Exception:
            handle_operator_exception(self, "Fit weights failed")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{asset.name}: {maps} combinations, step {step}%, {infl} bones/vertex")
        return {"FINISHED"}


def _re4_asset_of(obj):
    """The imported RE4 UHD model an object belongs to (the armature or empty
    an imported .bin came in as), found up its parents - or None."""
    node = obj.parent
    while node is not None:
        if getattr(node, "albam_asset", None) is not None and node.albam_asset.app_id == APP_ID:
            return node
        node = node.parent
    return None


def _new_texture_images(mat):
    """Images bound to an RE4 material's texture slots that did not come
    from the game: each becomes a new texture in the character's pack."""
    found = []
    if not is_re4_material(mat):
        return found
    group = _shader_group(mat)
    for input_name in SLOT_INPUTS:
        if input_name not in group.inputs:
            continue
        for link in group.inputs[input_name].links:
            image = getattr(link.from_node, "image", None)
            if image is None:
                continue
            props = image.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
            if not props.pack_entry:
                found.append(image)
    return found


_SLOT_FIELDS_NOT_COPIED = ("tpl_id", "pack_id", "tpl_index", "tpl_slots", "pack_entry", "source_crc")


def _slot_image(mat, input_name):
    """The image bound to `input_name` of an RE4 material, or None."""
    if not is_re4_material(mat):
        return None
    group = _shader_group(mat)
    if input_name not in group.inputs:
        return None
    return next((lk.from_node.image for lk in group.inputs[input_name].links
                 if getattr(lk.from_node, "image", None) is not None), None)


def prepare_new_image(image, template_image, tpl_id):
    """Mark a texture the game does not have as an RE4 UHD one, the way an
    imported texture looks in the Albam panel: app set, slot values (format,
    wrap, filtering) taken from the original texture of the same slot, the
    model's .tpl and pack named. tpl_index stays -1 and pack_entry empty -
    that is what tells export to append it to the pack as a new texture."""
    image.albam_asset.app_id = APP_ID
    dst = image.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
    if template_image is not None:
        src = template_image.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
        for name in getattr(type(src), "__annotations__", {}):
            if name not in _SLOT_FIELDS_NOT_COPIED:
                try:
                    setattr(dst, name, getattr(src, name))
                except (AttributeError, TypeError):
                    pass
        dst.pack_id = src.pack_id
    dst.tpl_id = tpl_id or dst.tpl_id
    dst.tpl_index = -1
    dst.tpl_slots = ""
    dst.pack_entry = ""
    dst.source_crc = 0


SPECULAR_FIELDS = ("generic_specular_map", "intensity_specular_r", "intensity_specular_g",
                   "intensity_specular_b", "specular_scale")
FLAG_BUMP, FLAG_GENERIC_SPECULAR = 0x01, 0x02
# Leon's jacket (pl00_000), the most common normal + shine setting he has:
# used when no imported material has one to copy.
DEFAULT_SPECULAR = (0, 51, 51, 51, 50)


def _material_props(mat):
    return mat.albam_custom_properties.get_custom_properties_for_appid(APP_ID)


def specular_donor_values():
    """The shine (generic specular map, intensity, tiling) materials with a
    normal map use in the imported game models: the most common setting
    among RE4 materials that bind both. In RE4 a normal map shows almost only
    through specular highlights, so a normal map without shine is invisible."""
    from collections import Counter
    seen = Counter()
    for mat in bpy.data.materials:
        if not is_re4_material(mat):
            continue
        props = _material_props(mat)
        both = FLAG_BUMP | FLAG_GENERIC_SPECULAR
        if props.material_flag & both == both and props.generic_specular_map != 255 \
                and props.bump_map != 255:
            seen[tuple(getattr(props, f) for f in SPECULAR_FIELDS)] += 1
    return seen.most_common(1)[0][0] if seen else DEFAULT_SPECULAR


def give_normal_mapped_shine(mat, values):
    """Give `mat` the shine `values` if it binds a normal map but has none;
    True if it did. A material that already shines keeps its own."""
    if _slot_image(mat, "Normal NM") is None:
        return False
    props = _material_props(mat)
    if props.generic_specular_map != 255:
        return False
    for field, value in zip(SPECULAR_FIELDS, values):
        setattr(props, field, value)
    props.material_flag |= FLAG_GENERIC_SPECULAR
    return True


def autoset_re4(context):
    """The RE4 UHD behaviour of "Autoset texture params": get the selected
    meshes ready to export and say what was done.

    - materials from elsewhere (Principled...) become RE4 materials (template:
      the first RE4 material of the model they belong to, else any imported
      one); materials already RE4 are left as they are;
    - images the game does not have are counted: export appends each to the
      character's texture pack (nothing to set on them, unlike MT Framework,
      where the image needs a .tex path and type);
    - a mesh parented to an imported model but missing its RE4 header values
      (vertex scale, .tpl) gets them from that model's own mesh;
    - weights that name no RE4 bone are reported: the game reads bones by
      number, and such a vertex would be pinned to bone 0;
    - a material with a normal map but no shine gets the shine Leon's own
      normal-mapped materials use (specular_donor_values): without it the
      normal map barely shows in game.
    Returns a summary dict.
    """
    from .assembly import GROUP_OBJECT_PROPERTY, copy_part_properties
    objs = {o for o in context.selected_objects if o.type == "MESH"}
    if not objs:
        objs = {c for o in context.selected_objects for c in o.children_recursive if c.type == "MESH"}
    fallback = next((m for m in bpy.data.materials if is_re4_material(m)), None)
    summary = {"meshes": len(objs), "converted": 0, "already_re4": 0, "new_textures": set(),
               "header_filled": [], "foreign_weights": {}, "unweighted": {}, "shine_added": set()}
    shine = specular_donor_values()
    for obj in objs:
        asset = None if obj.get(GROUP_OBJECT_PROPERTY) else _re4_asset_of(obj)
        siblings = [m for m in (asset_meshes(asset) if asset else []) if m is not obj]
        template = next((s.material for m in [obj, *siblings] for s in m.material_slots
                         if is_re4_material(s.material)), None) or fallback
        if template is None:
            raise ValueError("import an RE4 UHD character first: its materials are the template")
        summary["already_re4"] += sum(1 for s in obj.material_slots if is_re4_material(s.material))
        summary["converted"] += convert_materials(obj, template)

        props = obj.data.albam_custom_properties.get_custom_properties_for_appid(APP_ID)
        source = next((m for m in siblings if m.data.albam_custom_properties
                       .get_custom_properties_for_appid(APP_ID).tpl_id), None)
        if source is not None and not props.tpl_id:
            copy_part_properties(source, obj)
            summary["header_filled"].append(obj.name)

        # Originals to take slot values from: the model's own materials, then
        # the template.
        originals = [s.material for m in siblings for s in m.material_slots
                     if is_re4_material(s.material)] + [template]
        for slot in obj.material_slots:
            for image in _new_texture_images(slot.material):
                input_name = next((n for n in SLOT_INPUTS if _slot_image(slot.material, n) == image),
                                  "Diffuse BM")
                template_image = next((img for mat in originals
                                       for img in [_slot_image(mat, input_name)]
                                       if img is not None and img.albam_custom_properties
                                       .get_custom_properties_for_appid(APP_ID).pack_entry), None)
                prepare_new_image(image, template_image, props.tpl_id)
                summary["new_textures"].add(image.name)
            if slot.material is not None and is_re4_material(slot.material) and \
                    give_normal_mapped_shine(slot.material, shine):
                summary["shine_added"].add(slot.material.name)

        names = {g.index: g.name for g in obj.vertex_groups}
        foreign = {names[g.group] for v in obj.data.vertices for g in v.groups
                   if g.weight > 0 and not names.get(g.group, "").isdigit()}
        if foreign:
            summary["foreign_weights"][obj.name] = sorted(foreign)[:6]
        unweighted = sum(1 for v in obj.data.vertices
                         if not any(g.weight > 0 and names.get(g.group, "").isdigit() for g in v.groups))
        if unweighted and not obj.get(GROUP_OBJECT_PROPERTY):
            summary["unweighted"][obj.name] = unweighted
    # The game takes at most 3 bones per vertex and 255 distinct weight
    # combinations per part (past that the unpatched game is reported to
    # crash). Replace with selection fits a part's weights; a model weighted
    # by hand and placed under the armature never went through it - a body
    # brought in that way had 4821 combinations. Fitted here, on the meshes
    # the part will write (shown ones), once per part.
    summary["weights_fitted"] = []
    parts = {}
    for obj in objs:
        if obj.get(GROUP_OBJECT_PROPERTY):
            continue   # group objects are fitted when they are split back (sync_group)
        asset = _re4_asset_of(obj)
        if asset is not None:
            parts[asset.name] = asset
    for asset in parts.values():
        meshes = asset_meshes(asset)
        shown = [m for m in meshes if m.visible_get()] or meshes
        over = any(sum(1 for g in v.groups if g.weight > 0) > MAX_INFLUENCES
                   for m in shown for v in m.data.vertices)
        before = count_weight_maps(shown)
        if before > MAX_WEIGHT_MAPS or over:
            _step, maps, infl = fit_weights(shown)
            summary["weights_fitted"].append((asset.name, before, maps))
    summary["new_textures"] = sorted(summary["new_textures"])
    summary["shine_added"] = sorted(summary["shine_added"])
    return summary


def autoset_message(summary):
    """The message box text for an autoset_re4 summary."""
    lines = [f"RE4 UHD: {summary['meshes']} mesh(es) ready to export.",
             f"Materials: {summary['already_re4']} already RE4, {summary['converted']} converted.",
             f"New textures (added to the character's pack on export): {len(summary['new_textures'])}" +
             (f" - {', '.join(summary['new_textures'][:4])}" if summary["new_textures"] else "")]
    for name, before, after in summary.get("weights_fitted", []):
        lines.append(f"Weights fitted to the game's limits on {name}: {before} combinations -> {after} "
                     f"(max 255, 3 bones per vertex)")
    if summary.get("shine_added"):
        lines.append(f"Shine (specular) added so the normal map shows in game: "
                     f"{', '.join(summary['shine_added'][:4])}")
    if summary["header_filled"]:
        lines.append(f"RE4 mesh properties filled in on: {', '.join(summary['header_filled'])}")
    for name, groups in summary["foreign_weights"].items():
        lines.append(f"WARNING {name}: weighted to bones the game does not have ({', '.join(groups)}) - "
                     f"use Replace with selection, or Transfer skinweights from an imported mesh")
    for name, count in summary["unweighted"].items():
        lines.append(f"WARNING {name}: {count} vertices have no RE4 bone weight and would stick to "
                     f"bone 0")
    return "\n".join(lines)
