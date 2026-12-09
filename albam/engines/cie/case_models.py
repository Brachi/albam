"""The guns' models in the attache case.

The attache case and the merchant draw every item with a model of its own,
kept in SS/<language>/ss_pzzl.dat - a DAT of 408 entries where entry 2 * item
is the item's .bin (one bone, a simplified copy of the in-hand model) and the
entry after it its .tpl (the item's textures in pack 3b0000LL, see
case_textures). `item` is the number the examine model is named by
(SS/item/idm023 and entry 70 are the handgun). Found 08/12/2026: stretching
entry 70 stretched the handgun in the case, while stretching Em/wep02.udas
and SS/cmn/ss_wep02.dat (another screen's, pack 20000002) did not.

A gun's case model is its in-hand body part turned, scaled and moved: the
catalog's `case_model` on the weapon's target gives the entry, the in-hand
part (`part`, its udas entry), the .tpl that part draws with (`tpl`) and
the 3x4 affine map from the part's vertices to the case model's (`matrix`,
row-major), fitted on the original files by research/tools/gen_case_models.py
(about 0.01 mm off, the handgun scaled by 16/15).

add_case_models, run on what Export Character ARC packages for a weapon: if
the mod changed that part's mesh, the part is mapped into the case model's
space and written over the case entry in every language's ss_pzzl.dat. Its
materials draw with the case copies of their textures; a material whose
texture has no case copy keeps the case's main one. The case model's own
materials drawing textures the in-hand part does not use - the shadow
quad (300 x 200) the case lays under every item - are carried over as they
are.
"""
from . import chararc

CASE_ARCHIVE = "SS/{}/ss_pzzl.dat"
LANGUAGE_CODES = {0: "jpn", 1: "eng", 2: "fra", 3: "ger", 4: "ita", 5: "esp", 6: "cht", 9: "chs"}
# Each case file and the pack its .tpls draw from (one copy per language,
# pack base | language code). ss_pzzl is Leon's case; Separate Ways and
# Assignment Ada draw theirs from omk_pzzl - the same meshes, textures of
# their own (seen in game 09/12/2026: painting pack 2e numbered those two
# modes' cases and left Leon's alone). A target's case_model names its file
# with `archive` (default ss_pzzl).
CASE_ARCHIVES = {"ss_pzzl": 0x3b000000, "omk_pzzl": 0x2e000000}


def case_languages(archive="ss_pzzl"):
    """{case pack id: language} of a case file (see CASE_ARCHIVES)."""
    return {CASE_ARCHIVES[archive] | code: language for code, language in LANGUAGE_CODES.items()}


# which language's ss_pzzl.dat draws from which copy of pack 3b
CASE_LANGUAGES = case_languages()
NO_TEXTURE = 0xFF
TEXTURE_FIELDS = ("diffuse_map", "bump_map", "opacity_map", "generic_specular_map", "custom_specular_map")
# material_flag bit of each optional slot (see re4-uhd-bin.ksy)
FLAG_BITS = {"bump_map": 0x01, "generic_specular_map": 0x02, "opacity_map": 0x04,
             "custom_specular_map": 0x10}


# ------------------------------------------------------------- geometry
def _parse(data):
    from .structs.re4_uhd_bin import Re4UhdBin
    model = Re4UhdBin.from_bytes(bytes(data))
    model._read()
    return model


def _arrays(model):
    import numpy
    return (numpy.array([(p.x, p.y, p.z) for p in model.vertex_positions], float),
            numpy.array([(t.u, t.v) for t in model.texcoords], float))


def fit_affine(part_bin, case_bin, min_pairs=12):
    """(3x4 matrix, corners kept, corners paired, median miss) mapping the
    in-hand part's vertices onto the case model's, or None when they share
    too few UVs. Pairs are the case corners whose UV is found at exactly one
    position of the part; the fit is redone without the worst ones until it
    settles."""
    import numpy
    ppos, puv = _arrays(_parse(part_bin))
    cpos, cuv = _arrays(_parse(case_bin))
    where = {}
    for p, t in zip(ppos, puv):
        where.setdefault(tuple(numpy.round(t, 5)), set()).add(tuple(numpy.round(p, 3)))
    pairs = []
    for c, t in zip(cpos, cuv):
        found = where.get(tuple(numpy.round(t, 5)), ())
        if len(found) == 1:
            pairs.append((next(iter(found)), c))
    if len(pairs) < min_pairs:
        return None
    a = numpy.array([p for p, _c in pairs])
    b = numpy.array([c for _p, c in pairs])
    a1 = numpy.hstack([a, numpy.ones((len(a), 1))])
    keep = numpy.ones(len(a), bool)
    for _ in range(8):
        m, *_ = numpy.linalg.lstsq(a1[keep], b[keep], rcond=None)
        miss = numpy.linalg.norm(a1 @ m - b, axis=1)
        new_keep = miss < max(numpy.median(miss) * 3, 0.5)
        if new_keep.sum() < min_pairs or (new_keep == keep).all():
            break
        keep = new_keep
    return m.T, int(keep.sum()), len(pairs), float(numpy.median(miss))


def _tpl_slots(tpl_bytes):
    from .tpl_io import read_tpl
    return [(s.pack_id, s.texture_id) for s in read_tpl(tpl_bytes)[1]]


def _fit_in_cell(positions, gun_count, case_corners):
    """Shrink and slide the gun's corners (the first `gun_count`) into its cell.

    The cell is the shadow quad the case lays under the item (the corners
    after the gun's); without one, the case model's own extent. A gun that
    already fits is left where the fit put it.
    """
    import numpy

    points = numpy.asarray(positions, float)
    gun = points[:gun_count]
    cell = points[gun_count:]
    if not len(cell):
        cell = numpy.asarray([(c.x, c.y, c.z) for c in case_corners], float)
    if not len(gun) or not len(cell):
        return positions
    low, high = cell[:, :2].min(0), cell[:, :2].max(0)
    g_low, g_high = gun[:, :2].min(0), gun[:, :2].max(0)
    extent = numpy.maximum(g_high - g_low, 1e-6)
    scale = min(1.0, *((high - low) / extent))
    centre = numpy.concatenate([(g_low + g_high) / 2, [gun[:, 2].mean()]])
    gun = centre + (gun - centre) * scale
    g_low, g_high = gun[:, :2].min(0), gun[:, :2].max(0)
    gun[:, :2] += numpy.clip(0, low - g_low, None) + numpy.clip(0, None, high - g_high)
    points[:gun_count] = gun
    return [tuple(p) for p in points]


# ------------------------------------------------------------- simplifying
def simplified_part(part_bin, max_corners):
    """`part_bin` (an in-hand part) with Blender's Decimate (collapse) brought
    down to at most `max_corners` corners, as a model build_case_bin takes in
    place of the part's bytes: the same materials, each drawing the
    triangles that were its own, as strips. UVs, vertex colours and the
    part's own normals are carried through the collapse as corner data.

    For the case only: there the gun is drawn a few centimetres long, and a
    gun brought from another game with tens of thousands of corners pushes
    the case file past what the game loads (see CASE_ARCHIVE_BUDGET)."""
    from types import SimpleNamespace as NS
    import bmesh
    import bpy
    from .mesh import _MATERIAL_BYTE_FIELDS, _MATERIAL_NO_TEXTURE_FIELDS, _build_faces

    model = _parse(part_bin)
    faces, ranges = _build_faces(model)
    pos = [(p.x, p.y, p.z) for p in model.vertex_positions]
    nrm = [(n.x, n.y, n.z) for n in model.normals]
    uvs = [(t.u, t.v) for t in model.texcoords]
    cols = [(c.r / 255, c.g / 255, c.b / 255, c.a / 255) for c in (model.vertex_colors or [])]
    if len(cols) != len(pos):
        cols = [(1.0, 1.0, 1.0, 1.0)] * len(pos)

    bm = bmesh.new()
    welded = {}
    for p in pos:
        key = tuple(round(c, 5) for c in p)
        if key not in welded:
            welded[key] = bm.verts.new(p)
    uv_layer = bm.loops.layers.uv.new("uv")
    col_layer = bm.loops.layers.float_color.new("col")
    nrm_layer = bm.loops.layers.float_vector.new("nrm")
    for material, (start, end) in enumerate(ranges):
        for face in faces[start:end]:
            verts = [welded[tuple(round(c, 5) for c in pos[i])] for i in face]
            if len(set(verts)) < 3:
                continue
            try:
                f = bm.faces.new(verts)
            except ValueError:             # the same triangle twice (both sides)
                continue
            f.material_index = material
            for loop, i in zip(f.loops, face):
                loop[uv_layer].uv = uvs[i]
                loop[col_layer] = cols[i]
                loop[nrm_layer] = nrm[i]
    mesh = bpy.data.meshes.new("albam_case_simplify")
    bm.to_mesh(mesh)
    bm.free()
    for _ in model.materials:
        mesh.materials.append(None)
    obj = bpy.data.objects.new("albam_case_simplify", mesh)
    bpy.context.scene.collection.objects.link(obj)
    try:
        decimate = obj.modifiers.new("simplify", "DECIMATE")
        decimate.decimate_type = "COLLAPSE"
        ratio = max_corners / max(len(pos), 1)
        for _attempt in range(6):          # strips and seams make corners per triangle vary
            decimate.ratio = max(0.005, min(1.0, ratio))
            result = _decimated(obj, model, bpy)
            count = sum(len(s) for strips in result[1] for s in strips)
            if count <= max_corners or decimate.ratio <= 0.005:
                break
            ratio *= max_corners / count * 0.95
    finally:
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(mesh)
    corners, strips_per_material = result
    positions, normals, texcoords, colors, materials = [], [], [], [], []
    for material, strips in zip(model.materials, strips_per_material):
        for strip in strips:
            for i in strip:
                p, n, t, c = corners[i]
                positions.append(NS(x=p[0], y=p[1], z=p[2]))
                normals.append(NS(x=n[0], y=n[1], z=n[2]))
                texcoords.append(NS(u=t[0], v=t[1]))
                colors.append(NS(**{k: max(0, min(255, round(v * 255))) for k, v in zip("rgba", c)}))
        fields = {a: getattr(material, a) for a in _MATERIAL_BYTE_FIELDS + _MATERIAL_NO_TEXTURE_FIELDS}
        face_index = NS(strips=[NS(ftype=6, fcount=len(s)) for s in strips],
                        num_triangles=sum(len(s) - 2 for s in strips))
        materials.append(NS(face_index=face_index, **fields))
    return NS(vertex_positions=positions, normals=normals, texcoords=texcoords,
              vertex_colors=colors, materials=materials)


def _decimated(obj, model, bpy):
    """(corners, [strips of each material]) of `obj` as its modifiers leave
    it: a corner is (position, normal, uv, rgba), shared by the triangles
    that agree on all four."""
    from .mesh import _strips_from_triangles
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    out = evaluated.to_mesh()
    try:
        out.calc_loop_triangles()
        uv = out.uv_layers[0].uv if out.uv_layers else None
        col = out.attributes.get("col")
        vec = out.attributes.get("nrm")
        corners, ids, per_material = [], {}, [[] for _ in model.materials]
        for tri in out.loop_triangles:
            triangle = []
            for loop in tri.loops:
                p = tuple(out.vertices[out.loops[loop].vertex_index].co)
                n = tuple(vec.data[loop].vector) if vec else tuple(tri.normal)
                length = sum(c * c for c in n) ** 0.5 or 1.0
                n = tuple(c / length for c in n)
                t = tuple(uv[loop].vector) if uv else (0.0, 0.0)
                c = tuple(col.data[loop].color) if col else (1.0, 1.0, 1.0, 1.0)
                key = (tuple(round(x, 5) for x in p), tuple(round(x, 3) for x in n),
                       tuple(round(x, 5) for x in t), tuple(round(x, 3) for x in c))
                if key not in ids:
                    ids[key] = len(corners)
                    corners.append((p, n, t, c))
                triangle.append(ids[key])
            if len(set(triangle)) == 3:
                per_material[min(tri.material_index, len(per_material) - 1)].append(tuple(triangle))
    finally:
        evaluated.to_mesh_clear()
    return corners, [_strips_from_triangles(tris) if tris else [] for tris in per_material]


def build_case_bin(part_bin, case_bin, matrix, slot_map, main_slot, num_tpl=None, fit_cell=True):
    """The case model made from `part_bin` (an in-hand part, as exported).

    Positions go through `matrix` (3x4), normals through its inverse
    transpose. The bone, weights, flags and slot count are the case model's
    (`case_bin`). Materials keep their strips; their texture slots become the
    case's through `slot_map` ({part slot: case slot}) - a diffuse with no
    case copy draws with `main_slot`, any other slot with none is dropped.
    The case model's materials drawing a slot nothing in `slot_map` lands on
    are appended with their own corners. `num_tpl` replaces the case's
    slot count; `fit_cell` False keeps a grown gun as big as it got.
    `part_bin` may be a model simplified_part made.
    """
    import numpy
    from mathutils import Vector
    from .mesh import (_MATERIAL_BYTE_FIELDS, _MATERIAL_NO_TEXTURE_FIELDS, _layout_and_write,
                       _serialize_normals, _serialize_uvs, _serialize_vec3s, _serialize_weights)
    from .structs.re4_uhd_bin import Re4UhdBin

    part = _parse(part_bin) if isinstance(part_bin, (bytes, bytearray)) else part_bin
    case = _parse(case_bin)
    linear = numpy.asarray(matrix, float).reshape(3, 4)
    rot, move = linear[:, :3], linear[:, 3]
    normal_map = numpy.linalg.inv(rot).T

    def corners(model):
        return (list(model.vertex_positions), list(model.normals), list(model.texcoords),
                list(model.vertex_colors or []))

    def counts(model):
        return [sum(s.fcount for s in m.face_index.strips) for m in model.materials]

    positions, normals, uvs, colors = [], [], [], []
    for p in part.vertex_positions:
        positions.append(tuple(rot @ (p.x, p.y, p.z) + move))
    for n in part.normals:
        v = normal_map @ (n.x, n.y, n.z)
        normals.append(tuple(v / (numpy.linalg.norm(v) or 1)))
    uvs = [(t.u, t.v) for t in part.texcoords]
    colors = [(c.r, c.g, c.b, c.a) for c in (part.vertex_colors or [])]

    materials = [(m, slot_map) for m in part.materials]
    kept_slots = set(slot_map.values())
    c_pos, c_nrm, c_uv, c_col = corners(case)
    first = 0
    for material, count in zip(case.materials, counts(case)):
        if material.diffuse_map not in kept_slots and material.diffuse_map != NO_TEXTURE:
            for i in range(first, first + count):
                positions.append((c_pos[i].x, c_pos[i].y, c_pos[i].z))
                v = Vector((c_nrm[i].x, c_nrm[i].y, c_nrm[i].z))
                normals.append(tuple(v.normalized()))
                uvs.append((c_uv[i].u, c_uv[i].v))
                if c_col:
                    colors.append((c_col[i].r, c_col[i].g, c_col[i].b, c_col[i].a))
            materials.append((material, None))
        first += count
    if fit_cell:
        positions = _fit_in_cell(positions, len(part.vertex_positions), c_pos)

    dst = Re4UhdBin()
    header = dst.UhdBinHeader(_parent=dst, _root=dst._root)
    for attribute in ("offset_bones", "unk_00", "unk_01", "offset_vertex_colors",
                      "offset_vertex_texcoord", "offset_weights", "num_weights",
                      "num_bones", "num_materials", "offset_materials", "flags", "num_tpl",
                      "vertex_scale", "unk_02", "num_weights2", "offset_morphs",
                      "offset_vertex_position", "offset_vertex_normals", "num_vertices",
                      "num_vertex_normals", "version_flags", "offset_bonepairs",
                      "offset_adjacents", "offset_index_buffer", "offset_index_buffer2"):
        setattr(header, attribute, getattr(case.header, attribute))
    if num_tpl is not None:
        header.num_tpl = num_tpl
    dst.header = header
    dst.bones = []
    for bone in case.bones:
        dst_bone = dst.Bone(_parent=dst, _root=dst._root)
        for attribute in ("bone_id", "parent", "filler", "x", "y", "z"):
            setattr(dst_bone, attribute, getattr(bone, attribute))
        dst_bone._check()
        dst.bones.append(dst_bone)
    dst.weights = _serialize_weights(dst, [(tuple(w.bone_ids), tuple(w.weights), w.count)
                                           for w in (case.weights or [])])
    dst.vertex_positions = _serialize_vec3s(dst, positions)
    # _serialize_normals takes Blender's axes and writes (x, z, -y): these are
    # the file's already (the gun showed up dark with them turned, 08/12/2026)
    dst.normals = _serialize_normals(dst, [(x, -z, y) for x, y, z in normals])
    dst.texcoords = _serialize_uvs(dst, uvs)
    total = len(positions)
    if case.header.offset_index_buffer:
        dst.indexes = [0] * total
        dst.indexes2 = [0] * total
    dst.vertex_colors = []
    for rgba in (colors if len(colors) == total else [(255, 255, 255, 255)] * total):
        color = dst.Rgba(_parent=dst, _root=dst._root)
        color.r, color.g, color.b, color.a = rgba
        color._check()
        dst.vertex_colors.append(color)

    dst.materials = []
    for material, mapping in materials:
        out = dst.Material(_parent=dst, _root=dst._root)
        for attribute in _MATERIAL_BYTE_FIELDS + _MATERIAL_NO_TEXTURE_FIELDS:
            setattr(out, attribute, getattr(material, attribute))
        if mapping is not None:
            for field in TEXTURE_FIELDS:
                slot = getattr(material, field)
                if slot == NO_TEXTURE:
                    continue
                new = mapping.get(slot, main_slot if field == "diffuse_map" else NO_TEXTURE)
                setattr(out, field, new)
                if new == NO_TEXTURE and field in FLAG_BITS:
                    out.material_flag &= ~FLAG_BITS[field]
        face_index = dst.FaceIndex(_parent=out, _root=dst._root)
        strips = []
        for src in material.face_index.strips:
            strip = dst.Strip(_parent=face_index, _root=dst._root)
            strip.ftype, strip.fcount = src.ftype, src.fcount
            strip._check()
            strips.append(strip)
        face_index.strip_count = len(strips)
        face_index.strips = strips
        face_index.num_triangles = material.face_index.num_triangles
        body = 4 + 4 * len(strips)
        face_index.buffer_size = body + (-body % 16)
        face_index.padding = b"\0" * (face_index.buffer_size - body)
        face_index._check()
        out.face_index = face_index
        out._check()
        dst.materials.append(out)
    return _layout_and_write(dst, total, template_header=case.header)


# ------------------------------------------------------------- export
def _slot_map(part_tpl, case_tpl, case_textures, pack_id, case_pack):
    """{part slot: case slot} for the part's slots whose texture has a copy
    in the case's .tpl, and the case slot of the main (first) copy."""
    case_slots = {texture: i for i, (pid, texture) in enumerate(_tpl_slots(case_tpl))}
    copies = {}
    for entry in case_textures:
        index = entry["case"].get(f"{case_pack:08x}")
        if index is not None and index in case_slots:
            copies[entry["source"]] = case_slots[index]
    mapping = {i: copies[texture] for i, (pid, texture) in enumerate(_tpl_slots(part_tpl))
               if pid == pack_id and texture in copies}
    main = copies.get(case_textures[0]["source"], 0)
    return mapping, main


def reshaped_part(exported, rel, target, game):
    """The gun's case-model part as the mod exports it, or None when the mod
    leaves its mesh as the game has it (or the catalog has no case model)."""
    info = (target or {}).get("case_model")
    if not info:
        return None
    stem = rel.replace("\\", "/").rsplit("/", 1)[-1].split(".")[0].lower()
    part = {n.lower(): d for n, d in exported}.get(f"{stem}_{info['part']:03d}.bin")
    if part is None or part == chararc.udas_entries(game.payload(rel))[info["part"]][1]:
        return None
    return part


def repainted_redrawn(exported, rel, target, game):
    """Whether the mod repaints an in-hand texture whose case texture is
    redrawn (catalog `redrawn`: the case texture is no copy of it, so the case
    model drawing it is rebuilt with the in-hand UVs - the riot gun's)."""
    from .weapon_hands import _pack_texture
    pack_id = chararc._model_pack_id(rel)
    for entry in (target or {}).get("case_textures", []):
        if not entry.get("redrawn"):
            continue
        prefix = f"{pack_id:08x}_{entry['source']:03d}."
        mine = [d for n, d in exported if n.lower().startswith(prefix)]
        if mine and mine[-1] != _pack_texture(game, pack_id, entry["source"]):
            return True
    return False


def _diffuse_slots(bin_bytes):
    from .weapon_hands import TEXTURE_FIELDS as FIELD_BYTES, _material_offsets
    return {bin_bytes[start + FIELD_BYTES[0]] for start in _material_offsets(bin_bytes)} - {NO_TEXTURE}


def _new_case_textures(arc, exported, game, pack_id, part_slots, missing, case_tpl, main, case_pack,
                       contexts):
    """Copies of the part's textures in `missing` (part slots drawing a texture
    of the weapon's pack the case has no copy of - a gun replaced with one
    bringing textures of its own) appended to every copy of the case's pack,
    at the size and in the format of its main texture. Returns (the case .tpl
    with a slot for each, {part slot: case slot})."""
    from .case_textures import _resized
    from .tpl_io import TplSlot, build_tpl, read_tpl
    from .weapon_hands import _encode, _pack_texture, _pixels
    magic, slots = read_tpl(case_tpl)
    main_slot = slots[main]
    template = _pack_texture(game, case_pack, main_slot.texture_id)
    size = _pixels(template).shape[:2]
    copies = game.pack_files(case_pack)
    count = len(chararc.pack_info(game.payload(copies[0]))[1])
    slots, mapping = list(slots), {}
    for rank, part_slot in enumerate(missing):
        texture = part_slots[part_slot][1]
        prefix = f"{pack_id:08x}_{texture:03d}."
        mine = [d for n, d in exported if n.lower().startswith(prefix)]
        source = mine[-1] if mine else _pack_texture(game, pack_id, texture)
        data = _encode(_resized(_pixels(source), *size), template)
        for pack_rel in copies:
            arc.bind(chararc.make_target("pack", pack_rel, count + rank), "append", data,
                     contexts=list(contexts), base_sha256=chararc.sha256_hex(game.payload(pack_rel)),
                     label=f"attache case texture {texture} ({case_pack:08x})")
        mapping[part_slot] = len(slots)
        slots.append(TplSlot(main_slot.info, case_pack, count + rank))
    return build_tpl(magic, slots), mapping


def add_case_models(arc, exported, rel, target, game, contexts=()):
    """Bind the gun's case model, made from its edited in-hand part, into
    every language's ss_pzzl.dat. Returns a note, or None when the mod leaves
    that part's mesh as the game has it and repaints no redrawn texture (or
    the catalog has no case model)."""
    info = (target or {}).get("case_model")
    if not info:
        return None
    stem = rel.replace("\\", "/").rsplit("/", 1)[-1].split(".")[0].lower()
    entries = chararc.udas_entries(game.payload(rel))
    tpl_name = f"{stem}_{info['tpl']:03d}.tpl"
    mine = {n.lower(): d for n, d in exported}
    part = reshaped_part(exported, rel, target, game)
    if part is None:
        if not repainted_redrawn(exported, rel, target, game):
            return None
        part = entries[info["part"]][1]
    part_tpl = mine.get(tpl_name, entries[info["tpl"]][1])
    pack_id = chararc._model_pack_id(rel)
    shipped = len(chararc.pack_info(game.payload(game.pack_files(pack_id)[0]))[1])
    archive = info.get("archive", "ss_pzzl")
    written, shape, simplified = 0, bytes(part), None
    built, alive = {}, []      # the case meshes are the same in every language: built once each

    def build(shape, case_bin, mapping, main, num_tpl):
        key = (id(shape), case_bin, tuple(sorted(mapping.items())), main, num_tpl)
        if key not in built:
            alive.append(shape)     # its id stays its own while the key is in use
            built[key] = build_case_bin(shape, case_bin, info["matrix"], mapping, main, num_tpl=num_tpl)
        return built[key]
    for case_pack, language in sorted(case_languages(archive).items()):
        case_rel = f"SS/{language}/{archive}.dat"
        if not game.exists(case_rel):
            continue
        payload = game.payload(case_rel)
        cases = chararc.dat_entries(payload)
        case_bin, case_tpl = cases[info["entry"]][1], cases[info["entry"] + 1][1]
        mapping, main = _slot_map(part_tpl, case_tpl, target.get("case_textures", []), pack_id, case_pack)
        # a texture the mod adds to the weapon's pack has no copy in the case: it
        # gets one (the game's own textures without one keep the case's main one)
        part_slots = _tpl_slots(part_tpl)
        missing = [i for i in sorted(_diffuse_slots(part) - set(mapping))
                   if i < len(part_slots) and part_slots[i][0] == pack_id and part_slots[i][1] >= shipped]
        num_tpl = None
        if missing:
            case_tpl, extra = _new_case_textures(arc, exported, game, pack_id, part_slots, missing,
                                                 case_tpl, main, case_pack, contexts)
            mapping.update(extra)
            num_tpl = len(_tpl_slots(case_tpl))
            arc.bind(chararc.make_target("dat", case_rel, info["entry"] + 1), "replace", case_tpl,
                     contexts=list(contexts), base_sha256=chararc.sha256_hex(payload),
                     label=f"attache case textures ({language})")
        data = build(shape, case_bin, mapping, main, num_tpl)
        # a gun too heavy for the case file is simplified for it (the merchant
        # crashed past CASE_ARCHIVE_BUDGET): once, kept for the other languages
        room = CASE_ARCHIVE_BUDGET - (len(payload) - len(case_bin)) - CASE_FILE_MARGIN
        for _attempt in range(4):
            if len(data) <= room:
                break
            model = _parse(shape) if isinstance(shape, bytes) else shape
            corners = len(model.vertex_positions)
            shape = simplified_part(part, int(corners * room / len(data) * 0.9))
            simplified = len(shape.vertex_positions)
            data = build(shape, case_bin, mapping, main, num_tpl)
        arc.bind(chararc.make_target("dat", case_rel, info["entry"]), "replace", data,
                 contexts=list(contexts), base_sha256=chararc.sha256_hex(payload),
                 label=f"attache case model ({language})")
        written += 1
    if not written:
        return None
    note = f"attache case: model in {written} languages"
    return note + (f", simplified to {simplified:,} corners to fit the case file" if simplified else "")


# ------------------------------------------------------------- the file's size
# The game loads ss_pzzl.dat into memory it set aside beforehand (bio4.exe
# 0x78af13), not memory the size of the file. Measured in game (09/12/2026):
# the English one at 1,440,000 bytes (Striker, rifle and Chicago Typewriter
# rebuilt) played in the case and at the merchant; at 1,450,336 (and the riot
# gun) showing the riot gun at the merchant crashed the game inside a .tpl
# loaded after it. The riot gun alone (1,374,336) played.
CASE_ARCHIVE_BUDGET = 1_440_000
# kept free when simplifying a gun for the case: the .tpl and the DAT's alignment
CASE_FILE_MARGIN = 4096


def _redrawn_textures(catalog=None):
    """{case entry: {case pack id: texture index}} of the case textures that
    are redrawn with their case model (catalog `redrawn`)."""
    redrawn = {}
    for char in (catalog or chararc.load_catalog()).get("characters", {}).values():
        for target in char.get("targets", []):
            info = target.get("case_model")
            for entry in target.get("case_textures", []) if info else []:
                if entry.get("redrawn"):
                    redrawn.setdefault(info["entry"], {}).update(
                        {int(pack, 16): index for pack, index in entry["case"].items()})
    return redrawn


def _restore_pack_texture(outputs, game, pack_id, index):
    """Put the game's own texture `index` back into every copy of pack
    `pack_id` in `outputs`."""
    from .archive import _assemble_pack, _build_pack_entry
    from .structs.pack import Pack
    for rel in game.pack_files(pack_id):
        out_rel = rel[:-4] if rel.lower().endswith(".lfs") else rel
        if out_rel not in outputs:
            continue
        pack = Pack.from_bytes(outputs[out_rel])
        pack._read()
        entries = list(pack.file_entries)
        datas = [bytes(e.data.raw_data) for e in entries]
        base = Pack.from_bytes(game.payload(rel))
        base._read()
        datas[index] = bytes(base.file_entries[index].data.raw_data)
        outputs[out_rel] = _assemble_pack(pack_id, [(_build_pack_entry(e, d), True)
                                                    for e, d in zip(entries, datas)])


def fit_case_budget(outputs, game, catalog=None):
    """Give each language's ss_pzzl.dat and omk_pzzl.dat (Ada's case: the
    merchant crashed with it at 1,871,168 bytes, 09/12/2026) in `outputs`
    (finished files, as a
    bake leaves them) its rebuilt case models back as the game has them,
    largest growth first, until it weighs what played (CASE_ARCHIVE_BUDGET).
    A redrawn case texture goes back with its model. Returns notes."""
    import re
    notes = []
    redrawn = _redrawn_textures(catalog)
    for rel in sorted(outputs):
        match = re.fullmatch(r"ss/(\w+)/(?:ss|omk)_pzzl\.dat", rel.replace("\\", "/").lower())
        if not match or len(outputs[rel]) <= CASE_ARCHIVE_BUDGET or not game.exists(rel):
            continue
        shipped = game.payload(rel)
        original, now = chararc.dat_entries(shipped), chararc.dat_entries(outputs[rel])
        grown = sorted(((len(now[i][1]) - len(original[i][1]), i) for i in range(len(original))
                        if now[i][1] != original[i][1] and original[i][0].upper() == "BIN"), reverse=True)
        restored, payload = {}, outputs[rel]
        for _growth, index in grown:
            if len(payload) <= CASE_ARCHIVE_BUDGET:
                break
            restored[index] = original[index][1]
            if now[index + 1][1] != original[index + 1][1]:     # its .tpl, given new textures
                restored[index + 1] = original[index + 1][1]
            payload = chararc.rebuild_dat(outputs[rel], restored)
        if not restored:
            continue
        outputs[rel] = payload
        packs = {pack for pack, lang in CASE_LANGUAGES.items() if lang == match.group(1)}
        for index in restored:
            for pack_id, texture in redrawn.get(index, {}).items():
                if pack_id in packs:
                    _restore_pack_texture(outputs, game, pack_id, texture)
        fits = "" if len(payload) <= CASE_ARCHIVE_BUDGET else " (still over)"
        notes.append(f"{rel}: case models {', '.join(str(i) for i in sorted(restored))} left as the "
                     f"game has them, the file now {len(payload):,} bytes{fits} - at the merchant the "
                     f"game crashed with an attache case file over {CASE_ARCHIVE_BUDGET:,}")
    return notes
