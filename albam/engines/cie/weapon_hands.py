"""Hands of the weapons made only for Separate Ways Ada, on her other models.

When the player is Ada the game swaps each weapon for Ada's version of it.
Most of those draw her hands with the character's glove (body .tpl slot 6),
but the ones made only for Separate Ways Ada (her shotgun: wep13/19/42/45/46)
carry hands and no .tpl: they draw slot 0 of the character's body .tpl with
the UVs of pl16's hands. On pl16 that slot is her bare hand; on Mercenaries
Ada (pl0b) and Assignment Ada (pl0c) it is the belt strip, so the hands came
out as belt leather (seen in game 02/12/2026).

The catalog asks for the fix with `sw_weapon_hands` on those targets.
apply_sw_weapon_hands, run on what Export Character ARC packages for them:

- appends to the character's pack her own hands, transferred onto pl16's
  hand UVs (transfer_glove: for each texel of pl16's hand poses 013-017, the
  texel at the nearest point of the same pose of her own hands). Her hands
  are the mod's when it edits them (bare hands, a new glove), else the game's;
- body .tpl slot 0 = that glove, the slot 0 it had (the belt) moves to a new
  last slot;
- every texture field 0 of the parts drawn with the body .tpl (`parts`: the
  body, the knife, the hand poses) now names that last slot.

The other weapons (handgun, rifle) carry hands drawn with the slot her own
hand poses draw (the glove, slot 6) and those poses' UVs. When the mod's hand
poses no longer draw it (bare hands put on), that slot gets a new image: the
mod's hands painted onto those UVs (_glove_slot).

The weapon archives stay as they are: Leon and Separate Ways Ada see no change.
A body .tpl whose slot 0 is not the original's any more (the fix applied
before, or the modder's own choice) is left alone.
"""
import os
import re
import tempfile

from . import chararc
from .tpl_io import TplSlot, build_tpl, read_tpl

# material record: diffuse, bump, opacity, generic specular, custom specular
TEXTURE_FIELDS = (12, 13, 14, 15, 23)


def _material_offsets(bin_bytes):
    import io
    from kaitaistruct import KaitaiStream
    from .structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    stream = KaitaiStream(io.BytesIO(bin_bytes))
    stream.seek(parsed.header.offset_materials)
    out = []
    for _ in range(parsed.header.num_materials):
        out.append(stream.pos())
        Re4UhdBin.Material(stream, parsed, parsed)._read()
    return out


def texture_fields(bin_bytes):
    """Every texture slot field of the model's materials, in order."""
    return [bin_bytes[start + f] for start in _material_offsets(bin_bytes) for f in TEXTURE_FIELDS]


def repoint_slot(bin_bytes, old, new):
    data = bytearray(bin_bytes)
    for start in _material_offsets(bin_bytes):
        for f in TEXTURE_FIELDS:
            if data[start + f] == old:
                data[start + f] = new
    return bytes(data)


# --------------------------------------------------------------- the glove
def _mesh(bin_bytes):
    """(positions, faces, uvs, diffuse slot of each face)."""
    from .mesh import _build_faces
    from .structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    faces, ranges = _build_faces(parsed)
    diffuse = [bin_bytes[start + TEXTURE_FIELDS[0]] for start in _material_offsets(bin_bytes)]
    slot_of = [diffuse[m] for m, (a, b) in enumerate(ranges) for _ in range(a, b)]
    positions = [(v.x, v.y, v.z) for v in parsed.vertex_positions]
    uvs = [(t.u, t.v) for t in parsed.texcoords]
    kept = [i for i, f in enumerate(faces) if len(set(f)) == 3]
    return positions, [tuple(faces[i]) for i in kept], uvs, [slot_of[i] for i in kept]


def _pixels(data):
    """RGBA float array (rows from the top) of a pack texture."""
    import bpy
    import numpy
    fd, path = tempfile.mkstemp(suffix=".dds" if data[:4] == b"DDS " else ".tga")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    try:
        img = bpy.data.images.load(path)
        w, h = img.size
        px = numpy.array(img.pixels[:], dtype=numpy.float32).reshape(h, w, 4)[::-1].copy()
        bpy.data.images.remove(img)
    finally:
        os.remove(path)
    return px


def _pack_texture(game, pack_id, index):
    rel = [r for r in game.pack_files(pack_id) if r.startswith("ImagePackHD")]
    rel = rel or game.pack_files(pack_id)
    return chararc._original_entry("pack", rel[0], game.payload(rel[0]), index, {})


def _texture_bytes(files, pack_id, index):
    """A texture the mod writes (appended or replaced), or None."""
    prefix = f"{pack_id:08x}_{index:03d}."
    return next((d for n, d in files.items() if os.path.basename(n).lower().startswith(prefix)), None)


def transfer_glove(game, model_rel, config, exported=()):
    """(hands, bare hand, (w, h)): RGBA arrays (rows from the top) in the
    layout of pl16's hand image - the character's own hands carried onto it.

    The hands are the mod's when it writes them: its hand poses (`exported`
    `<stem>_013.bin`...), its body .tpl and its textures, so bare hands in the
    mod give bare weapon hands and a new glove a new glove; otherwise the
    game's. Each face is sampled from the texture its material draws."""
    hand_entries = chararc.udas_entries(game.payload(config["hand_model"]))
    hand_slot = read_tpl(hand_entries[config["hand_tpl"]][1])[1][0]
    skin = _pixels(_pack_texture(game, hand_slot.pack_id, hand_slot.texture_id))
    targets = {part: hand_entries[part][1] for part in config["hand_parts"]}
    return _transfer(game, model_rel, config, exported, targets, skin), skin, (skin.shape[1], skin.shape[0])


def _transfer(game, model_rel, config, exported, targets, base):
    """`base` (RGBA, rows from the top) with each texel that `targets`
    ({hand part: .bin}) map through their UVs painted from the character's
    hands at the nearest point of the same pose (see transfer_glove)."""
    import numpy
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from mathutils.geometry import barycentric_transform

    files = {os.path.basename(n).lower(): d for n, d in exported}
    stem = os.path.basename(model_rel).split(".")[0].lower()
    own_entries = chararc.udas_entries(game.payload(model_rel))
    pack_id = chararc._model_pack_id(model_rel)
    body_tpl = files.get(f"{stem}_{config['body_tpl']:03d}.tpl", own_entries[config["body_tpl"]][1])
    slots = read_tpl(body_tpl)[1]
    images = {}

    def image(slot_index):
        if slot_index not in images:
            slot = slots[min(slot_index, len(slots) - 1)]
            pid = slot.pack_id or pack_id
            data = _texture_bytes(files, pid, slot.texture_id) or _pack_texture(game, pid, slot.texture_id)
            images[slot_index] = _pixels(data)
        return images[slot_index]

    h, w = base.shape[:2]
    out = numpy.zeros_like(base)
    filled = numpy.zeros((h, w), dtype=bool)

    for part, target in targets.items():
        dst_pos, dst_faces, dst_uv, _slots = _mesh(target)
        own = files.get(f"{stem}_{part:03d}.bin", own_entries[part][1])
        src_pos, src_faces, src_uv, src_slots = _mesh(own)
        tree = BVHTree.FromPolygons([Vector(p) for p in src_pos], src_faces)
        for face in dst_faces:
            uv = [Vector((dst_uv[i][0] * w, dst_uv[i][1] * h, 0.0)) for i in face]
            xyz = [Vector(dst_pos[i]) for i in face]
            x0, x1 = int(max(0, min(p.x for p in uv))), int(min(w - 1, max(p.x for p in uv)))
            y0, y1 = int(max(0, min(p.y for p in uv))), int(min(h - 1, max(p.y for p in uv)))
            for py in range(y0, y1 + 1):
                for px in range(x0, x1 + 1):
                    c = Vector((px + 0.5, py + 0.5, 0.0))
                    # inside test through barycentric weights in UV space
                    d = (uv[1].y - uv[2].y) * (uv[0].x - uv[2].x) + (uv[2].x - uv[1].x) * (uv[0].y - uv[2].y)
                    if abs(d) < 1e-9:
                        continue
                    a = ((uv[1].y - uv[2].y) * (c.x - uv[2].x) + (uv[2].x - uv[1].x) * (c.y - uv[2].y)) / d
                    b = ((uv[2].y - uv[0].y) * (c.x - uv[2].x) + (uv[0].x - uv[2].x) * (c.y - uv[2].y)) / d
                    if a < -0.01 or b < -0.01 or a + b > 1.01:
                        continue
                    point = xyz[0] * a + xyz[1] * b + xyz[2] * (1 - a - b)
                    hit, _normal, index, _dist = tree.find_nearest(point)
                    if hit is None:
                        continue
                    sf = src_faces[index]
                    s_uv = barycentric_transform(hit, *[Vector(src_pos[i]) for i in sf],
                                                 *[Vector((src_uv[i][0], src_uv[i][1], 0.0)) for i in sf])
                    glove = image(src_slots[index])
                    gh, gw = glove.shape[:2]
                    gx = min(gw - 1, max(0, int(s_uv.x * gw)))
                    gy = min(gh - 1, max(0, int(s_uv.y * gh)))
                    out[py, px] = glove[gy, gx]
                    filled[py, px] = True
    # grow the baked texels a few pixels over the seams, then the bare hand
    for _ in range(4):
        grown = filled.copy()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            src = numpy.roll(numpy.roll(filled, dy, 0), dx, 1) & ~grown
            out[src] = numpy.roll(numpy.roll(out, dy, 0), dx, 1)[src]
            grown |= src
        filled = grown
    out[~filled] = base[~filled]
    out[..., 3] = 1.0
    return out


def _encode(pixels, original):
    import bpy
    from .textures import _encode_like
    h, w = pixels.shape[:2]
    img = bpy.data.images.new("albam_sw_weapon_hands", w, h, alpha=True)
    try:
        img.pixels.foreach_set(pixels[::-1].ravel())
        img.update()
        data, _ext = _encode_like(img, original)
    finally:
        bpy.data.images.remove(img)
    return data


# --------------------------------------------------------------- the package
def apply_sw_weapon_hands(exported, rel, target, game):
    """(exported, note) with the fixes described above, or (exported, None)
    when the catalog does not ask for them or the model already has them.
    `exported` is [(name, bytes)] as build_from_exports takes it."""
    config = (target or {}).get("sw_weapon_hands")
    if not config or not game.exists(config["hand_model"]):
        return exported, None
    exported, slot0 = _sw_weapons(exported, rel, config, game)
    exported, glove = _glove_slot(exported, rel, config, game)
    notes = [n for n in (slot0, glove) if n]
    return exported, "; ".join(notes) or None


def _next_index(files, pack_id, game):
    """The pack index after the game's pack and the textures `files` add."""
    hd = [r for r in game.pack_files(pack_id) if r.startswith("ImagePackHD")] or game.pack_files(pack_id)
    count = len(chararc.pack_info(game.payload(hd[0]))[1])
    taken = [int(m.group(1)) for n in files
             for m in [re.fullmatch(rf"{pack_id:08x}_(\d+)\.\w+", os.path.basename(n).lower())] if m]
    return max([count - 1] + taken) + 1


def _glove_slot(exported, rel, config, game):
    """The other weapons (handgun, rifle) carry hands drawn with the slot the
    character's own hand poses draw (the glove, 6 on pl0b) and those poses'
    UVs. When the mod's hand poses no longer draw it (Separate Ways Ada's bare
    hands put on), that slot gets a new image: the glove with the mod's hands
    painted over the hand poses' UVs, so those weapons show the same hands.
    Seen in game 07/12/2026: shotgun bare, handgun and rifle still gloved."""
    stem = os.path.basename(rel).split(".")[0].lower()
    pack_id = chararc._model_pack_id(rel)
    entries = chararc.udas_entries(game.payload(rel))
    files = dict(exported)
    names = {os.path.basename(n).lower(): n for n in files}
    edited = [p for p in config["hand_parts"] if f"{stem}_{p:03d}.bin" in names]
    original_slots = {s for p in config["hand_parts"] for s in _mesh(entries[p][1])[3]}
    if not edited or len(original_slots) != 1:
        return exported, None
    glove_slot = original_slots.pop()
    for p in config["hand_parts"]:
        data = files[names[f"{stem}_{p:03d}.bin"]] if p in edited else entries[p][1]
        if glove_slot in _mesh(data)[3]:
            return exported, None   # the glove is still drawn: it stays theirs
    tpl_name = f"{stem}_{config['body_tpl']:03d}.tpl"
    magic, current = read_tpl(files.get(tpl_name, entries[config["body_tpl"]][1]))
    _m, original = read_tpl(entries[config["body_tpl"]][1])
    slot = current[glove_slot]
    if (slot.pack_id, slot.texture_id) != (original[glove_slot].pack_id, original[glove_slot].texture_id):
        return exported, None
    pid = slot.pack_id or pack_id
    source = _pack_texture(game, pid, slot.texture_id)
    base = _pixels(_texture_bytes(files, pid, slot.texture_id) or source)
    targets = {p: entries[p][1] for p in config["hand_parts"]}
    hands = _transfer(game, rel, config, exported, targets, base)
    index = _next_index(files, pack_id, game)
    slots = list(current)
    slots[glove_slot] = TplSlot(slot.info, pack_id, index)
    out = [(n, d) for n, d in exported if n != tpl_name]
    out.append((tpl_name, build_tpl(magic, slots)))
    out.append((f"{pack_id:08x}_{index:03d}.dds", _encode(hands, source)))
    return out, (f"{stem}: the mod's hands on the hands of her other weapons (handgun, rifle) - "
                 f"body .tpl slot {glove_slot}")


def _sw_weapons(exported, rel, config, game):
    stem = os.path.basename(rel).split(".")[0].lower()
    pack_id = chararc._model_pack_id(rel)
    entries = chararc.udas_entries(game.payload(rel))
    files = dict(exported)
    tpl_name = f"{stem}_{config['body_tpl']:03d}.tpl"
    magic, current = read_tpl(files.get(tpl_name, entries[config["body_tpl"]][1]))
    _m, original = read_tpl(entries[config["body_tpl"]][1])
    if (current[0].pack_id, current[0].texture_id) != (original[0].pack_id, original[0].texture_id):
        return exported, None

    index = _next_index(files, pack_id, game)

    names = {os.path.basename(n).lower() for n in files}
    edited = [p for p in config["hand_parts"] if f"{stem}_{p:03d}.bin" in names]
    glove, _skin, _size = transfer_glove(game, rel, config, exported)
    hand_entries = chararc.udas_entries(game.payload(config["hand_model"]))
    hand_slot = read_tpl(hand_entries[config["hand_tpl"]][1])[1][0]
    image = _encode(glove, _pack_texture(game, hand_slot.pack_id, hand_slot.texture_id))
    belt = len(current)
    tpl = build_tpl(magic, [TplSlot(hand_slot.info, pack_id, index)] + list(current[1:]) + [current[0]])

    out = [(n, d) for n, d in exported if n != tpl_name]
    out.append((tpl_name, tpl))
    out.append((f"{pack_id:08x}_{index:03d}.dds", image))
    for part in config["parts"]:
        name = f"{stem}_{part:03d}.bin"
        data = files.get(name, entries[part][1])
        moved = repoint_slot(data, 0, belt)
        if moved != data:
            out = [(n, d) for n, d in out if n != name] + [(name, moved)]
    whose = "the mod's edited hands" if edited else "Ada's own glove"
    note = (f"{stem}: {whose} on the hands of her Separate Ways weapons (shotgun) - body .tpl "
            f"slot 0, the belt moved to slot {belt}")
    return out, note
