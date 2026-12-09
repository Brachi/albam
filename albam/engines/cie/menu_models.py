"""The gun a character holds on the inventory screen.

The inventory screen draws the character holding the equipped gun from
SS/cmn/ss_<weapon>.dat (ss_wep54.dat for Em/wep54.udas, Ada's Blacktail): a
.tpl, byte-for-byte copies of the weapon's body and hand parts, and the pose.
Its .tpl draws from pack 2000NNNN, copies of the weapon's own textures (pack
20000054 holds 02000054 #4). Seen 09/12/2026: a mod replacing Ada's Blacktail
with another gun showed the new gun in her hand and the Blacktail on the
inventory screen.

add_menu_models, run on what Export Character ARC packages for a weapon: a
part of that file the mod changed is written over its copy there, drawing the
copies of its textures in the screen's pack - a texture with no copy there (a
new one the mod brought) is appended to that pack; a repainted texture
repaints its copy.
"""
import struct

from . import chararc

MENU_ARCHIVE = "SS/cmn/ss_{}.dat"
NUM_TPL_OFFSET = 0x24      # the .bin header's slot count
NO_TEXTURE = 0xFF


def _thumb(data):
    from .case_textures import _resized
    from .weapon_hands import _pixels
    return _resized(_pixels(data), 32, 32)[..., :3] * 255


def _part_tpl(entries, part):
    """Index of the .tpl a part draws with: the nearest one before it with as
    many slots as the part says (the nearest at all, failing that)."""
    from .tpl_io import read_tpl
    want = struct.unpack_from("<I", entries[part][1], NUM_TPL_OFFSET)[0]
    tpls = [i for i, (ext, d) in enumerate(entries) if ext == "TPL" and len(read_tpl(d)[1]) == want]
    if not tpls:
        return None
    before = [i for i in tpls if i < part]
    return max(before) if before else min(tpls, key=lambda i: abs(i - part))


def _screen_sized(data, largest):
    """`data` as it is, or scaled down (both sides by the same factor of 2)
    until its longer side is at most `largest`."""
    from .case_textures import _resized
    from .weapon_hands import _encode, _pixels
    px = _pixels(data)
    h, w = px.shape[:2]
    while max(h, w) > largest and min(h, w) > 1:
        h, w = h // 2, w // 2
    if (h, w) == px.shape[:2]:
        return data
    return _encode(_resized(px, h, w), data)


def _remapped(bin_bytes, mapping, num_tpl):
    """`bin_bytes` with every material's texture slots renamed by `mapping`
    (all at once) and its slot count set to `num_tpl`."""
    from .weapon_hands import TEXTURE_FIELDS, _material_offsets
    data = bytearray(bin_bytes)
    for start in _material_offsets(bin_bytes):
        for f in TEXTURE_FIELDS:
            if data[start + f] != NO_TEXTURE:
                data[start + f] = mapping.get(data[start + f], data[start + f])
    struct.pack_into("<I", data, NUM_TPL_OFFSET, num_tpl)
    return bytes(data)


def _used_slots(bin_bytes):
    from .weapon_hands import texture_fields
    return sorted(set(texture_fields(bin_bytes)) - {NO_TEXTURE})


def add_menu_models(arc, exported, rel, target, game, contexts=()):
    """Bind the changed parts (and repainted textures) of a weapon into the
    inventory screen's copy of it. Returns a note, or None when the mod leaves
    those parts and textures as the game has them (or the weapon has none)."""
    from .case_textures import _resized
    from .tpl_io import TplSlot, build_tpl, read_tpl
    from .weapon_hands import _encode, _pack_texture, _pixels
    stem = rel.replace("\\", "/").rsplit("/", 1)[-1].split(".")[0].lower()
    menu_rel = MENU_ARCHIVE.format(stem)
    if not stem.startswith("wep") or not game.exists(menu_rel):
        return None
    payload = game.payload(menu_rel)
    menu = chararc.dat_entries(payload)
    tpl_at = next((i for i, (ext, _d) in enumerate(menu) if ext.upper() == "TPL"), None)
    if tpl_at is None:
        return None
    entries = chararc.udas_entries(game.payload(rel))
    mine = {n.lower(): d for n, d in exported}
    pack_id = chararc._model_pack_id(rel)

    shipped_count = len(chararc.pack_info(game.payload(game.pack_files(pack_id)[0]))[1])
    # the weapon's textures the mod repaints or adds: {index: bytes}
    painted = {}
    for name, data in exported:
        owner, _, digits = name.rpartition(".")[0].rpartition("_")
        if owner.lower() == f"{pack_id:08x}" and digits.isdigit():
            t = int(digits)
            if t >= shipped_count or data != _pack_texture(game, pack_id, t):
                painted[t] = data
    changed = {}
    for i, (ext, data) in enumerate(menu):
        if ext.upper() != "BIN":
            continue
        j = next((j for j, (e, d) in enumerate(entries) if e == "BIN" and d == data), None)
        new = mine.get(f"{stem}_{j:03d}.bin") if j is not None else None
        if new is not None and new != data:
            changed[i] = (j, new)
    if not changed and not any(t < shipped_count for t in painted):
        return None

    magic, slots = read_tpl(menu[tpl_at][1])
    slots = list(slots)
    menu_pack = slots[0].pack_id
    copies_rel = game.pack_files(menu_pack)
    count = len(chararc.pack_info(game.payload(copies_rel[0]))[1])
    # which of the weapon's textures each texture of the screen's pack copies
    own = {t: _thumb(_pack_texture(game, pack_id, t)) for t in range(shipped_count)}
    copy_of = {}
    for k, slot in enumerate(slots):
        shot = _thumb(_pack_texture(game, menu_pack, slot.texture_id))
        best = min(own, key=lambda t: float(abs(own[t] - shot).mean()))
        if float(abs(own[best] - shot).mean()) < 2:
            copy_of.setdefault(best, k)

    def bind_pack(index, op, data, label):
        for pack_rel in copies_rel:
            arc.bind(chararc.make_target("pack", pack_rel, index), op, data, contexts=list(contexts),
                     base_sha256=chararc.sha256_hex(game.payload(pack_rel)), label=label)

    for t, k in copy_of.items():
        if t in painted:
            original = _pack_texture(game, menu_pack, slots[k].texture_id)
            data = _encode(_resized(_pixels(painted[t]), *_pixels(original).shape[:2]), original)
            bind_pack(slots[k].texture_id, "replace", data, f"inventory screen texture {t}")

    # a new texture is copied no bigger than the screen's own copies are
    largest = max(max(_pixels(_pack_texture(game, menu_pack, s.texture_id)).shape[:2]) for s in slots)
    added = 0
    for i, (j, new) in sorted(changed.items()):
        tpl_index = _part_tpl(entries, j)
        tpl_name = f"{stem}_{tpl_index:03d}.tpl" if tpl_index is not None else None
        part_slots = read_tpl(mine.get(tpl_name, entries[tpl_index][1]))[1] if tpl_name else []
        # the screen's copy of a part names the screen's .tpl slot for slot: a
        # slot drawing what it drew in the game stays as it is
        shipped_slots = read_tpl(entries[tpl_index][1])[1] if tpl_name else []
        mapping = {}
        for s in _used_slots(new):
            if s >= len(part_slots) or part_slots[s].pack_id != pack_id:
                continue
            now = (part_slots[s].pack_id, part_slots[s].texture_id)
            if s < len(shipped_slots) and (shipped_slots[s].pack_id, shipped_slots[s].texture_id) == now:
                continue
            t = part_slots[s].texture_id
            if t not in copy_of:
                data = _screen_sized(painted.get(t) or _pack_texture(game, pack_id, t), largest)
                bind_pack(count + added, "append", data, f"inventory screen texture {t}")
                copy_of[t] = len(slots)
                slots.append(TplSlot(part_slots[s].info, menu_pack, count + added))
                added += 1
            mapping[s] = copy_of[t]
        changed[i] = _remapped(new, mapping, len(slots))
    for i, data in changed.items():
        arc.bind(chararc.make_target("dat", menu_rel, i), "replace", data, contexts=list(contexts),
                 base_sha256=chararc.sha256_hex(payload), label=f"inventory screen part {i}")
    if added:
        arc.bind(chararc.make_target("dat", menu_rel, tpl_at), "replace", build_tpl(magic, slots),
                 contexts=list(contexts), base_sha256=chararc.sha256_hex(payload),
                 label="inventory screen textures")
    parts = f"{len(changed)} parts" if changed else "textures"
    return f"inventory screen ({menu_rel}): {parts}" + (f", {added} new textures" if added else "")
