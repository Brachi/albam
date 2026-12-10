"""The guns of the attache case.

The attache case and the merchant's screens draw each gun with a small,
square copy of its in-hand texture kept in pack 3b0000LL, one copy of the
pack per language (3b000000, the Japanese one, holds its textures in an
order of its own). Found by painting every texture of those packs and
comparing them with the weapons' own packs, 08/12/2026; the gun examined
from the case is another model again (SS/item/idmNNN.bin, pack 43000NNN).

The catalog says which texture of a weapon's pack each gun's case copy is
made from (`case_textures` on its target: `source` = the texture of the
weapon's own pack, `case` = {pack id: texture index} for every language).
apply_case_textures, run on what Export Character ARC packages for a
weapon: a source texture the mod changed is scaled to the size of each case
copy and written over it, in that copy's format. A weapon whose source
texture is the game's own leaves the case alone.
"""
from . import chararc


def _resized(px, h, w):
    """`px` (rows from the top) resampled to h x w: an area average when
    shrinking, which is what the game's copies are. Shrinking by whole
    factors on both sides averages blocks of pixels (the same result, in a
    fraction of the time: 1.8 s for 2048 -> 1024 the general way)."""
    import numpy
    sh, sw = px.shape[:2]
    if h <= sh and w <= sw and sh % h == 0 and sw % w == 0:
        fy, fx = sh // h, sw // w
        blocks = numpy.asarray(px, numpy.float32).reshape(h, fy, w, fx, px.shape[2])
        return numpy.ascontiguousarray(blocks.mean(axis=(1, 3)))
    # any other shrink: halve first while that stays at or above the target
    # (Blender's numpy took 19 s for one 2048 resample the general way)
    px = numpy.asarray(px, numpy.float32)
    even = px.shape[0] % 2 == 0 and px.shape[1] % 2 == 0
    while even and px.shape[0] // 2 >= h and px.shape[1] // 2 >= w:
        px = px.reshape(px.shape[0] // 2, 2, px.shape[1] // 2, 2, px.shape[2]).mean(axis=(1, 3))
        even = px.shape[0] % 2 == 0 and px.shape[1] % 2 == 0
    return _area_resized(px, h, w)


def _area_resized(px, h, w):
    """_resized for any sizes: a weighted area average (nearest when enlarging)."""
    import numpy
    sh, sw = px.shape[:2]

    def axis(n_in, n_out):
        # weights[i, j]: share of input j in output i
        edges = numpy.linspace(0, n_in, n_out + 1)
        weights = numpy.zeros((n_out, n_in), numpy.float32)
        for i in range(n_out):
            a, b = edges[i], edges[i + 1]
            if b - a < 1:   # enlarging: the nearest input
                weights[i, min(int((a + b) / 2), n_in - 1)] = 1
                continue
            for j in range(int(a), min(int(numpy.ceil(b)), n_in)):
                weights[i, j] = min(b, j + 1) - max(a, j)
            weights[i] /= weights[i].sum()
        return weights

    rows, cols = axis(sh, h), axis(sw, w)
    channels = px.shape[2]
    out = rows @ px.astype(numpy.float32).reshape(sh, sw * channels)          # h, sw*c
    out = out.reshape(h, sw, channels).transpose(0, 2, 1) @ cols.T            # h, c, w
    return numpy.ascontiguousarray(out.transpose(0, 2, 1))


def apply_case_textures(exported, rel, target, game):
    """(exported plus the case copies of the gun's changed textures, note),
    or (exported, None) when there is nothing to copy. `exported` is
    [(name, bytes)] as build_from_exports takes it."""
    entries = (target or {}).get("case_textures")
    if not entries:
        return exported, None
    from .case_models import repainted_redrawn, reshaped_part
    from .weapon_hands import _encode, _pack_texture, _pixels
    pack_id = chararc._model_pack_id(rel)
    # a redrawn case texture goes with its case model, rebuilt when the gun's
    # body or that texture changed
    reshaped = reshaped_part(exported, rel, target, game) is not None
    redraw = reshaped or repainted_redrawn(exported, rel, target, game)
    names = {n.lower() for n, _d in exported}
    added = []
    for entry in entries:
        prefix = f"{pack_id:08x}_{entry['source']:03d}."
        mine = [d for n, d in exported if n.lower().startswith(prefix)]
        source = _pack_texture(game, pack_id, entry["source"])
        if entry.get("redrawn") and redraw:
            mine = mine or [source]
        elif not mine or mine[-1] == source:
            continue
        px = _pixels(mine[-1])
        by_size = {}
        for case_pack, index in sorted(entry["case"].items()):
            case_id = int(case_pack, 16)
            if not game.pack_files(case_id):
                continue
            original = _pack_texture(game, case_id, index)
            ext = "dds" if original[:4] == b"DDS " else "tga"
            name = f"{case_id:08x}_{index:03d}.{ext}"
            # the mod writes that case texture itself, or another source of it
            # (a pack holding one texture twice) already did
            if name.lower() in names:
                continue
            names.add(name.lower())
            size = _pixels(original).shape[:2]
            if size not in by_size:
                by_size[size] = _resized(px, *size)
            added.append((name, _encode(by_size[size], original)))
    if not added:
        return exported, None
    return list(exported) + added, f"attache case: {len(added)} texture copies"
