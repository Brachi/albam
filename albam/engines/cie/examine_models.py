"""The gun examined from the attache case.

Examining a weapon in the case (or at the merchant) draws a model of its own,
SS/item/idmNNN.bin (NNN = the item in hex: idm023 for the handgun, the item
whose case model is ss_pzzl.dat entry 2 * 0x23 = 70) with SS/item/idmNNN.tpl
into pack 43000NNN. It is a finer mesh than the in-hand one (4076 corners
against 518 for the handgun) with UVs of its own, placed where the in-hand
body part lands turned and scaled - fitted by research/tools/
gen_examine_models.py into the catalog's `examine_model` (`file`, in-hand
`part` and `tpl`, 3x4 `matrix`), 08/12/2026.

Its UVs fit no texture the mod paints, so a gun whose body part or any
texture that part draws changed gets its examine model rebuilt from the
in-hand part: the part's mesh through the matrix, a .tpl of the part's slots
pointed at the examine pack, and the in-hand textures (the mod's, or the
game's where the mod left them) written over that pack's first entries. The
gun keeps its new size there: the examine screen has no cell to fit.
"""
from . import chararc
from .case_models import build_case_bin
from .tpl_io import build_tpl, read_tpl


def _texture_name(pack_id, index):
    return f"{pack_id:08x}_{index:03d}."


def add_examine_models(arc, exported, rel, target, game, contexts=()):
    """Bind the gun's examine model, made from its in-hand part and textures,
    when the mod changed either. Returns a note, or None when it changed
    neither (or the catalog has no examine model for it)."""
    from .weapon_hands import _pack_texture
    info = (target or {}).get("examine_model")
    if not info or not game.exists(info["file"] + ".bin"):
        return None
    stem = rel.replace("\\", "/").rsplit("/", 1)[-1].split(".")[0].lower()
    entries = chararc.udas_entries(game.payload(rel))
    mine = {n.lower(): d for n, d in exported}
    part = mine.get(f"{stem}_{info['part']:03d}.bin", entries[info["part"]][1])
    part_tpl = mine.get(f"{stem}_{info['tpl']:03d}.tpl", entries[info["tpl"]][1])
    magic, slots = read_tpl(part_tpl)

    textures, painted = [], False
    for slot in slots:
        prefix = _texture_name(slot.pack_id, slot.texture_id)
        theirs = [d for n, d in mine.items() if n.startswith(prefix)]
        original = _pack_texture(game, slot.pack_id, slot.texture_id)
        painted |= bool(theirs) and theirs[-1] != original
        textures.append(theirs[-1] if theirs else original)
    reshaped = part != entries[info["part"]][1] or part_tpl != entries[info["tpl"]][1]
    if not (reshaped or painted):
        return None

    idm_bin = game.payload(info["file"] + ".bin")
    idm_tpl = game.payload(info["file"] + ".tpl")
    pack_id = read_tpl(idm_tpl)[1][0].pack_id
    tpl = build_tpl(magic, [slot._replace(pack_id=pack_id, texture_id=i) for i, slot in enumerate(slots)])
    mapping = {i: i for i in range(len(slots))}
    data = build_case_bin(part, idm_bin, info["matrix"], mapping, 0, num_tpl=len(slots), fit_cell=False)
    for ext, payload, new in (("bin", idm_bin, data), ("tpl", idm_tpl, tpl)):
        arc.bind(chararc.make_target("file", f"{info['file']}.{ext}"), "replace", new,
                 contexts=list(contexts), base_sha256=chararc.sha256_hex(payload),
                 label=f"examine model .{ext}")
    named = [(f"{_texture_name(pack_id, i)}{'dds' if t[:4] == b'DDS ' else 'tga'}", t)
             for i, t in enumerate(textures)]
    pack_arc = chararc.build_from_exports({}, rel, named, game, contexts=contexts)
    for b in pack_arc.bindings:
        arc.bind(b.target, b.op, pack_arc.blobs[b.blob], contexts=list(b.contexts),
                 base_sha256=b.base_sha256, ext=b.ext, label=f"examine texture {b.label}")
    return "examine: model rebuilt from the gun in hand"
