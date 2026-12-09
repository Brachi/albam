"""RE4 UHD Character Archive (R4CA v2) - read, write, validate, build, bake.

A character package holds everything a mod changes about one character, as
*bindings*: "this blob replaces entry 2 of Em/pl00.udas", "this blob is
appended to pack 01000000". Only what changed is stored; the original game
files are read from the player's own install when the package is applied
("baked"), so a package is small, carries none of the untouched shipped data,
and several packages touching different parts of one character compose.

The binary layout is in structs/r4ca.ksy. Everything that says what a blob is
for lives in the JSON manifest as strings, so a target kind or context this
version does not know (a future "evd:" cutscene target, say) is skipped with
a warning by an older reader instead of breaking the package - unless the
binding is marked required.

This module has no bpy dependency: it is shared by the Blender operator, the
installer and the tests.

Target grammar
    udas:<path>#<index>   entry <index> of a UDAS container (path relative to
                          BIO4, without ".lfs"), e.g. udas:Em/pl00.udas#002
    pack:<path>#<index>   texture <index> of a pack,
                          e.g. pack:ImagePackHD/01000000.pack.yz2#003
    file:<path>           a whole single file, e.g. file:Etc/pl010a.bin
Ops: "replace" and "append" (udas/pack), "replace" (file).
"""
import hashlib
import json
import os
import re
import struct
import time
import zlib
from dataclasses import dataclass, field

MAGIC = b"R4CA"
VERSION = 2
FLAG_FULL = 0x1
HEADER_FORMAT = "<4sHHI4xQQQQI12x"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)
INDEX_FORMAT = "<32sQQQB7x"
INDEX_ENTRY_SIZE = struct.calcsize(INDEX_FORMAT)
CRC_OFFSET = 48  # where header_crc32 sits in HEADER_FORMAT
DATA_ALIGNMENT = 16
COMPRESSION_NONE = 0
COMPRESSION_ZLIB = 1

OPS = {"replace", "append"}
KNOWN_KINDS = {"udas", "pack", "file", "evd", "dat"}
# udas/pack entries are addressed by number, evd entries by their own name
# ("evd:Evd/r100s03.evd#event/model/ev0000/ev0001.bin").
TARGET_RE = re.compile(r"^(?P<kind>[a-z0-9_]+):(?P<path>[^#]+?)(?:#(?P<index>.+))?$")
TPL_MAGICS = (0x78563412, 0x12345678)

assert HEADER_SIZE == 64 and INDEX_ENTRY_SIZE == 64


class ArcError(ValueError):
    """A package that cannot be read, or cannot be applied as asked."""


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def sha1_hex(data):
    return hashlib.sha1(data).hexdigest()


# --------------------------------------------------------------------- model
@dataclass
class Binding:
    target: str
    op: str
    blob: str = ""                    # sha256 hex of the payload
    contexts: list = field(default_factory=list)
    required: bool = True
    base_sha256: str = ""             # sha256 of the original container payload
    ext: str = ""                     # entry extension, for udas appends
    label: str = ""
    # sha1 of the original entry / texture this binding replaces: checked at
    # bake time instead of base_sha256 where hashing every whole container up
    # front would be too slow (139 cutscene archives).
    original_sha1: str = ""

    def to_json(self):
        out = {"target": self.target, "op": self.op, "blob": self.blob,
               "contexts": list(self.contexts), "required": self.required}
        for key in ("base_sha256", "ext", "label", "original_sha1"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out

    @classmethod
    def from_json(cls, data):
        return cls(target=data["target"], op=data["op"], blob=data.get("blob", ""),
                   contexts=list(data.get("contexts", [])), required=bool(data.get("required", True)),
                   base_sha256=data.get("base_sha256", ""), ext=data.get("ext", ""),
                   label=data.get("label", ""), original_sha1=data.get("original_sha1", ""))


@dataclass
class CharacterArc:
    meta: dict = field(default_factory=dict)
    bindings: list = field(default_factory=list)
    blobs: dict = field(default_factory=dict)   # sha256 hex -> bytes
    flags: int = 0

    def add_blob(self, data):
        digest = sha256_hex(data)
        self.blobs.setdefault(digest, bytes(data))
        return digest

    def bind(self, target, op, data, **kwargs):
        binding = Binding(target=target, op=op, blob=self.add_blob(data), **kwargs)
        self.bindings.append(binding)
        return binding

    def manifest(self):
        meta = dict(self.meta)
        meta.setdefault("format", "R4CA")
        meta["format_version"] = VERSION
        meta.setdefault("game", "re4uhd")
        meta["bindings"] = [b.to_json() for b in self.bindings]
        meta["contexts_covered"] = sorted({c for b in self.bindings for c in b.contexts})
        return meta


def parse_target(target):
    """(kind, path, index or None) - or raises ArcError."""
    match = TARGET_RE.match(target or "")
    if not match:
        raise ArcError(f"malformed target {target!r}")
    kind, index = match.group("kind"), match.group("index")
    if index is not None and kind != "evd":
        if not index.isdigit():
            raise ArcError(f"malformed target {target!r}: a {kind} entry is addressed by number")
        index = int(index)
    return kind, match.group("path"), index


def make_target(kind, path, index=None):
    if index is None:
        return f"{kind}:{path}"
    return f"{kind}:{path}#{index}" if isinstance(index, str) else f"{kind}:{path}#{index:03d}"


# ------------------------------------------------------------- write / read
def write_arc(arc, compress=True):
    """The whole package as bytes."""
    manifest = arc.manifest()
    manifest.setdefault("created", time.strftime("%Y-%m-%dT%H:%M:%S"))
    manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")

    used = sorted({b.blob for b in arc.bindings if b.blob})
    missing = [d for d in used if d not in arc.blobs]
    if missing:
        raise ArcError(f"bindings name blobs the package does not hold: {missing}")

    stored = []
    for digest in used:
        raw = arc.blobs[digest]
        packed, method = raw, COMPRESSION_NONE
        if compress:
            candidate = zlib.compress(raw, 9)
            if len(candidate) < len(raw):
                packed, method = candidate, COMPRESSION_ZLIB
        stored.append((digest, raw, packed, method))

    manifest_offset = HEADER_SIZE
    index_offset = _align(manifest_offset + len(manifest_bytes))
    data_offset = _align(index_offset + len(stored) * INDEX_ENTRY_SIZE)

    index = bytearray()
    data = bytearray()
    for digest, raw, packed, method in stored:
        data += b"\x00" * (_align(len(data)) - len(data))
        index += struct.pack(INDEX_FORMAT, bytes.fromhex(digest), len(data), len(packed), len(raw), method)
        data += packed

    header = bytearray(struct.pack(HEADER_FORMAT, MAGIC, VERSION, arc.flags, len(stored),
                                   manifest_offset, len(manifest_bytes), index_offset,
                                   data_offset, 0))
    crc = zlib.crc32(bytes(header) + manifest_bytes + bytes(index)) & 0xFFFFFFFF
    struct.pack_into("<I", header, CRC_OFFSET, crc)

    out = bytearray(header)
    out += manifest_bytes
    out += b"\x00" * (index_offset - len(out))
    out += index
    out += b"\x00" * (data_offset - len(out))
    out += data
    return bytes(out)


def read_arc(data):
    """A CharacterArc from package bytes, with every integrity check done:
    magic, version, header CRC, each blob's size and SHA-256."""
    if len(data) < HEADER_SIZE:
        raise ArcError("too short to be an R4CA package")
    (magic, version, flags, blob_count, manifest_offset, manifest_size,
     index_offset, data_offset, crc) = struct.unpack_from(HEADER_FORMAT, data)
    if magic != MAGIC:
        raise ArcError(f"not an R4CA package (magic {magic!r})")
    if version != VERSION:
        raise ArcError(f"R4CA version {version} is not supported by this reader (needs {VERSION})")
    end_index = index_offset + blob_count * INDEX_ENTRY_SIZE
    if manifest_offset + manifest_size > len(data) or end_index > len(data) or data_offset > len(data):
        raise ArcError("package is truncated: its tables point past the end of the file")

    header = bytearray(data[:HEADER_SIZE])
    struct.pack_into("<I", header, CRC_OFFSET, 0)
    manifest_bytes = data[manifest_offset:manifest_offset + manifest_size]
    index_bytes = data[index_offset:end_index]
    if zlib.crc32(bytes(header) + manifest_bytes + index_bytes) & 0xFFFFFFFF != crc:
        raise ArcError("header checksum mismatch: the package is corrupt")

    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArcError(f"manifest is not valid JSON: {exc}") from exc

    blobs = {}
    for i in range(blob_count):
        digest, offset, stored_size, raw_size, method = struct.unpack_from(
            INDEX_FORMAT, data, index_offset + i * INDEX_ENTRY_SIZE)
        start = data_offset + offset
        if start + stored_size > len(data):
            raise ArcError(f"blob {i} runs past the end of the file")
        packed = data[start:start + stored_size]
        if method == COMPRESSION_ZLIB:
            raw = zlib.decompress(packed)
        elif method == COMPRESSION_NONE:
            raw = bytes(packed)
        else:
            raise ArcError(f"blob {i} uses unknown compression {method}")
        if len(raw) != raw_size or hashlib.sha256(raw).digest() != digest:
            raise ArcError(f"blob {i} fails its SHA-256 check: the package is corrupt")
        blobs[digest.hex()] = raw

    bindings = [Binding.from_json(b) for b in manifest.pop("bindings", [])]
    manifest.pop("contexts_covered", None)
    return CharacterArc(meta=manifest, bindings=bindings, blobs=blobs, flags=flags)


def validate_arc(arc, known_kinds=KNOWN_KINDS):
    """(errors, warnings) about what a package asks for, without touching
    any game file. Errors mean the package cannot be applied."""
    errors, warnings = [], []
    seen_replace = set()
    for b in arc.bindings:
        try:
            kind, path, index = parse_target(b.target)
        except ArcError as exc:
            errors.append(str(exc))
            continue
        if kind not in known_kinds:
            (errors if b.required else warnings).append(
                f"{b.target}: target kind {kind!r} is not supported by this version" +
                ("" if b.required else " - skipped"))
            continue
        if b.op not in OPS:
            errors.append(f"{b.target}: unknown op {b.op!r}")
        if b.blob not in arc.blobs:
            errors.append(f"{b.target}: blob {b.blob[:12]} is missing from the package")
        if kind in ("udas", "pack", "evd", "dat") and index is None:
            errors.append(f"{b.target}: a {kind} target needs an #index")
        if kind == "evd" and b.op != "replace":
            errors.append(f"{b.target}: evd entries can only be replaced")
        if kind == "dat" and b.op != "replace":
            errors.append(f"{b.target}: dat entries can only be replaced")
        if kind == "file" and (index is not None or b.op != "replace"):
            errors.append(f"{b.target}: a file target is replaced whole, with no #index")
        if kind == "udas" and b.op == "append" and not b.ext:
            errors.append(f"{b.target}: an appended udas entry needs its extension")
        if ".." in path.replace("\\", "/").split("/") or os.path.isabs(path):
            errors.append(f"{b.target}: path escapes the game folder")
        if b.op == "replace":
            if b.target in seen_replace:
                errors.append(f"{b.target}: replaced twice in one package")
            seen_replace.add(b.target)
    return errors, warnings


def _align(n, alignment=DATA_ALIGNMENT):
    return (n + alignment - 1) // alignment * alignment


# ------------------------------------------------------------- catalog
CATALOG_PATH = os.path.join(os.path.dirname(__file__), "data", "re4uhd_characters.json")
_catalog = None


def load_catalog(path=CATALOG_PATH):
    """The character catalog: which game resources depict which character,
    in which contexts, and how sure we are (see its status_legend)."""
    global _catalog
    if path != CATALOG_PATH:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    if _catalog is None:
        with open(CATALOG_PATH, encoding="utf-8") as f:
            _catalog = json.load(f)
    return _catalog


def catalog_lookup(archive_rel, catalog=None, char_id=None):
    """(character id, target) whose model is `archive_rel`, or (None, None).
    A cutscene holds several characters: `char_id` picks one (the first
    listed otherwise - Leon, in Ashley's cutscenes)."""
    catalog = catalog or load_catalog()
    wanted = archive_rel.replace("\\", "/").lower()
    wanted_char = char_id
    for char_id, char in catalog.get("characters", {}).items():
        if wanted_char and char_id != wanted_char:
            continue
        for target in char.get("targets", []):
            if target.get("model", "").lower() == wanted:
                return char_id, target
            if any(c.get("file", "").lower() == wanted for c in target.get("cutscenes", [])):
                return char_id, target
    return None, None


def bio4_relative(absolute_path):
    """(BIO4 dir, path relative to it without .lfs) for a file inside an
    install's BIO4 folder, or (None, None)."""
    parts = os.path.normpath(absolute_path).split(os.sep)
    lowered = [p.lower() for p in parts]
    if "bio4" not in lowered:
        return None, None
    i = len(lowered) - 1 - lowered[::-1].index("bio4")
    rel = "/".join(parts[i + 1:])
    if rel.lower().endswith(".lfs"):
        rel = rel[:-4]
    return os.sep.join(parts[:i + 1]), rel


# ------------------------------------------------------------- game access
# Decoding an HD pack's .lfs takes seconds in pure Python and every export
# reads the same originals again: kept for the session, keyed by the file's
# identity on disk so a file replaced on disk is read afresh.
_DECODED = {}
_DECODED_MAX = 8


def _decoded_file(path):
    from .archive import _read_payload
    st = os.stat(path)
    key = (os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns)
    if key not in _DECODED:
        if path.lower().endswith(".lfs"):
            data = _read_payload(path)[0]
        else:
            with open(path, "rb") as f:
                data = f.read()
        while len(_DECODED) >= _DECODED_MAX:
            _DECODED.pop(next(iter(_DECODED)))
        _DECODED[key] = data
    return _DECODED[key]


class GameFiles:
    """Read-only access to an install's BIO4 folder, the way the game reads
    it: X.lfs first, then plain X (see the E1 trace, report 13.1)."""

    def __init__(self, bio4_dir):
        self.bio4 = bio4_dir
        self._cache = {}

    def locate(self, rel):
        """The game's original of `rel`: the install's file, or Fluffy Mod
        Manager's backup of it while a mod installed through Fluffy has
        replaced it (see fluffy.py) - a package is always made against, and
        applied to, the originals."""
        from .fluffy import UnknownFluffyFolder, original_file
        base = os.path.join(self.bio4, rel.replace("/", os.sep))
        for candidate in (base + ".lfs", base):
            if os.path.isfile(candidate):
                try:
                    return original_file(candidate)
                except UnknownFluffyFolder as error:
                    raise ArcError(str(error))
        return None

    def exists(self, rel):
        return self.locate(rel) is not None

    def payload(self, rel):
        if rel not in self._cache:
            path = self.locate(rel)
            if path is None:
                raise ArcError(f"{rel} is not in the game folder {self.bio4}")
            self._cache[rel] = _decoded_file(path)
        return self._cache[rel]

    def pack_files(self, pack_id):
        """Every copy of a texture pack, as rels ('ImagePackHD/01000000.pack.yz2')."""
        found = []
        for folder in ("ImagePackHD", "ImagePack"):
            for name in (f"{pack_id:08x}.pack.yz2", f"{pack_id:08x}.pack"):
                rel = f"{folder}/{name}"
                if self.exists(rel):
                    found.append(rel)
                    break
        return found


# ------------------------------------------------------------- containers
def udas_entries(payload):
    """[(ext, bytes)] of a little-endian UDAS."""
    from .fs import udas_byte_order
    from .structs.udas import Udas
    if udas_byte_order(payload) != "<":
        raise ArcError("only the little-endian UDAS variant can be patched")
    u = Udas.from_bytes(payload)
    u._read()
    d = u.header.data_blocks
    return [(d.file_extension[i].ext, bytes(e.raw_data)) for i, e in enumerate(d.file_entries)]


def rebuild_udas(payload, entries):
    """A UDAS whose DAT block holds exactly `entries` [(ext, bytes)]: same
    block-table rules as archive._rebuild_udas, but entries may be added."""
    from .archive import (BLOCK_DESCRIPTOR_SIZE, BLOCK_TABLE_OFFSET, BLOCK_TERMINATOR,
                          BLOCK_TYPE_DAT, _build_dat_block)
    from .structs.udas import Udas
    u = Udas.from_bytes(payload)
    u._read()
    header = u.header
    block = _build_dat_block(entries)
    descriptors = [[d.block_type, d.size, d.unused, d.offset] for d in header.blocks]
    if descriptors[0][0] != BLOCK_TYPE_DAT:
        raise ArcError("the first block of this UDAS is not its DAT block")
    data_offset = header.data_offset
    out = bytearray(payload[:data_offset]) + block
    shift = len(block) - header.file_size
    descriptors[0][1] = len(block)
    for dsc in descriptors[1:]:
        if dsc[0] != BLOCK_TERMINATOR and dsc[3] > data_offset:
            dsc[3] += shift
    for i, dsc in enumerate(descriptors):
        struct.pack_into("<4I", out, BLOCK_TABLE_OFFSET + i * BLOCK_DESCRIPTOR_SIZE,
                         dsc[0] & 0xFFFFFFFF, dsc[1], dsc[2], dsc[3])
    trailing = data_offset + header.file_size
    if trailing < len(payload):
        out += payload[trailing:]
    return bytes(out)


def pack_info(payload):
    """(pack id, [entry extension]) of a pack payload."""
    from .fs import pack_entry_extension
    from .structs.pack import Pack
    p = Pack.from_bytes(payload)
    p._read()
    return p.pack_name, [pack_entry_extension(e) for e in p.file_entries]


def _texture_extension(data):
    return "dds" if data[:4] == b"DDS " else "tga"


# ------------------------------------------------------------- adapters
class UdasAdapter:
    kind = "udas"

    def apply(self, payload, ops):
        """ops: [(index, op, data, ext)] already de-conflicted."""
        entries = udas_entries(payload)
        count = len(entries)
        appends = sorted((i, data, ext) for i, op, data, ext in ops if op == "append")
        for index, op, data, ext in ops:
            if op == "replace":
                if index >= count:
                    raise ArcError(f"entry {index} does not exist (the container holds {count})")
                entries[index] = (entries[index][0], data)
        expected = list(range(count, count + len(appends)))
        if [i for i, _, _ in appends] != expected:
            raise ArcError(f"appended entries must be numbered {expected}, got "
                           f"{[i for i, _, _ in appends]}")
        entries.extend((ext.upper()[:4], data) for _i, data, ext in appends)
        return rebuild_udas(payload, entries)


class PackAdapter:
    kind = "pack"

    def apply(self, payload, ops):
        from .archive import _rebuild_pack
        pack_id, extensions = pack_info(payload)
        count = len(extensions)
        repl = {}
        for index, op, data, _ext in ops:
            if op == "replace":
                if index >= count:
                    raise ArcError(f"texture {index} does not exist (the pack holds {count})")
                repl[f"{pack_id:08x}_{index:03d}.{extensions[index]}"] = data
            else:
                repl[f"{pack_id:08x}_{index:03d}.{_texture_extension(data)}"] = data
        return _rebuild_pack(payload, repl)


EVD_ENTRY_ALIGNMENT = 32
EVD_TABLE_ENTRY_SIZE = 64
EVD_NAME_SIZE = 48


def evd_entries(payload):
    """[(table index, name, offset, span, size field)] in offset order - an
    entry runs to the next entry's offset (see fs.LfsFS._split_evd)."""
    from .structs.evd import Evd
    evd = Evd.from_bytes(payload)
    evd._read()
    table = list(evd.file_entries)
    order = sorted(range(len(table)), key=lambda i: table[i].offset)
    out = []
    for rank, i in enumerate(order):
        nxt = table[order[rank + 1]].offset if rank + 1 < len(order) else len(payload)
        e = table[i]
        out.append((i, e.name_file.replace("\\", "/").lstrip("/"), e.offset, nxt - e.offset, e.size))
    return evd.header.offst_bin_tbl, out


def rebuild_evd(payload, replacements):
    """An .evd with entries replaced ({entry name: bytes}).

    Everything before the first entry's data (header, event packets, file
    table) is kept; entries are written back in their offset order, unchanged
    ones byte for byte (padding included) and replaced ones padded to
    EVD_ENTRY_ALIGNMENT, and every table offset is updated. An entry's `size`
    word equals its span for .fcv/.lit/.eff/.mdt but not for .bin/.tpl, where
    it is a leftover the PC game does not read the entry by (a .tpl's is far
    larger than the file) - so it is rewritten only where it measured the
    entry's length, and kept otherwise.
    """
    table_offset, entries = evd_entries(payload)
    names = {name for _i, name, _o, _s, _z in entries}
    unknown = sorted(set(replacements) - names)
    if unknown:
        raise ArcError(f"{unknown} are not entries of this .evd")
    data_start = entries[0][2] if entries else len(payload)
    out = bytearray(payload[:data_start])
    for table_index, name, offset, span, size in entries:
        new_offset = len(out)
        if name in replacements:
            data = replacements[name]
            new_size = len(data) if size == span else size
            out += data
            out += b"\x00" * (-len(out) % EVD_ENTRY_ALIGNMENT)
        else:
            new_size = size
            out += payload[offset:offset + span]
        entry_at = table_offset + table_index * EVD_TABLE_ENTRY_SIZE
        struct.pack_into("<II", out, entry_at + EVD_NAME_SIZE, new_offset, new_size)
    return bytes(out)


class EvdAdapter:
    kind = "evd"

    def apply(self, payload, ops):
        return rebuild_evd(payload, {name: data for name, _op, data, _ext in ops})


class FileAdapter:
    kind = "file"

    def apply(self, payload, ops):
        (_index, _op, data, _ext), = ops
        return data


DAT_HEADER_SIZE = 16
DAT_ALIGNMENT = 32   # the entries of a plain DAT (SS/*/ss_pzzl.dat) start on 32 bytes


def _dat_table(payload):
    count = struct.unpack_from("<I", payload, 0)[0]
    offsets = list(struct.unpack_from(f"<{count}I", payload, DAT_HEADER_SIZE))
    names_at = DAT_HEADER_SIZE + 4 * count
    names = [payload[names_at + 4 * i:names_at + 4 * i + 4].rstrip(b"\0").decode("ascii", "replace")
             for i in range(count)]
    return offsets, names


def _span(offsets, names, index, size):
    """(start, end) of entry `index`: up to the next entry starting after it.
    An entry with no extension holds nothing."""
    start = offsets[index]
    if not names[index]:
        return start, start
    return start, next((o for o in offsets[index + 1:] if o > start), size)


def dat_entries(payload):
    """[(extension, bytes)] of a DAT, each entry with the padding after it."""
    offsets, names = _dat_table(payload)
    return [(names[i], payload[slice(*_span(offsets, names, i, len(payload)))])
            for i in range(len(offsets))]


def rebuild_dat(payload, replacements):
    """`payload` with entries replaced ({index: bytes}). Everything else is
    kept byte for byte; the entries after a replaced one move by the change
    in its (32-aligned) length."""
    offsets, names = _dat_table(payload)
    out = bytearray(payload)
    for index in sorted(replacements, key=lambda i: offsets[i], reverse=True):
        if not 0 <= index < len(offsets) or not names[index]:
            raise ArcError(f"entry {index} of the DAT holds nothing to replace")
        start, end = _span(offsets, names, index, len(out))
        data = bytes(replacements[index])
        data += b"\0" * (-len(data) % DAT_ALIGNMENT)
        shift = len(data) - (end - start)
        out[start:end] = data
        for i, o in enumerate(offsets):
            if o > start:
                offsets[i] = o + shift
    struct.pack_into(f"<{len(offsets)}I", out, DAT_HEADER_SIZE, *offsets)
    return bytes(out)


class DatAdapter:
    kind = "dat"

    def apply(self, payload, ops):
        """ops: [(index, op, data, ext)], replacements only."""
        for _index, op, _data, _ext in ops:
            if op != "replace":
                raise ArcError("dat entries can only be replaced")
        return rebuild_dat(payload, {index: data for index, _op, data, _ext in ops})


ADAPTERS = {a.kind: a for a in (UdasAdapter(), PackAdapter(), EvdAdapter(), FileAdapter(),
                                DatAdapter())}


# ------------------------------------------------------------- build
def build_from_exports(meta, archive_rel, exported, game, contexts=()):
    """A CharacterArc from what albam exported for one model archive.

    `exported` is [(display name, bytes)] as albam names them: entries of the
    archive as "<stem>_NNN.<ext>", pack textures as "<packid>_NNN.<ext>".
    Only what differs from the install is bound - an entry exported unedited
    produces no binding. A texture goes into every copy of its pack (HD and
    SD), which is what the game picks between.
    """
    arc = CharacterArc(meta=dict(meta))
    stem = os.path.basename(archive_rel).split(".")[0].lower()
    payload = game.payload(archive_rel)
    entries = udas_entries(payload)
    base = sha256_hex(payload)
    contexts = list(contexts)

    for name, data in exported:
        file_stem, _, ext = name.rpartition(".")
        owner, _, digits = file_stem.rpartition("_")
        if not digits.isdigit():
            raise ArcError(f"{name}: not a numbered entry name")
        index = int(digits)
        if owner.lower() == stem:
            target = make_target("udas", archive_rel, index)
            if index < len(entries):
                if entries[index][1] == data:
                    continue
                arc.bind(target, "replace", data, contexts=contexts, base_sha256=base, label=name)
            else:
                arc.bind(target, "append", data, contexts=contexts, base_sha256=base,
                         ext=ext.lower(), label=name)
        elif re.fullmatch(r"[0-9a-f]{8}", owner.lower()):
            pack_id = int(owner, 16)
            copies = game.pack_files(pack_id)
            if not copies:
                raise ArcError(f"{name}: texture pack {owner} is not in the game folder")
            for rel in copies:
                pack_payload = game.payload(rel)
                _pid, extensions = pack_info(pack_payload)
                target = make_target("pack", rel, index)
                op = "replace" if index < len(extensions) else "append"
                arc.bind(target, op, data, contexts=contexts,
                         base_sha256=sha256_hex(pack_payload), label=name)
        else:
            raise ArcError(f"{name}: belongs neither to {archive_rel} nor to a texture pack")
    return arc


def merge_arcs(meta, arcs):
    """One package holding every binding of `arcs` (a cutscene edit and the
    gameplay edit made from it), each target once - a later arc's binding
    replacing an earlier one's."""
    merged = CharacterArc(meta=dict(meta))
    by_target = {}
    for arc in arcs:
        for b in arc.bindings:
            by_target.pop(b.target, None)
            by_target[b.target] = (b, arc.blobs[b.blob])
    for b, data in by_target.values():
        merged.bind(b.target, b.op, data, contexts=list(b.contexts), required=b.required,
                    base_sha256=b.base_sha256, ext=b.ext, label=b.label, original_sha1=b.original_sha1)
    return merged


def _model_pack_id(model_rel):
    """A model's own texture pack: Em/pl15.udas -> 0x01000015, a weapon
    Em/wep38.udas -> 0x02000038 (every wep file with a .tpl draws from it)."""
    stem = os.path.basename(model_rel).split(".")[0].lower()
    if stem.startswith("wep"):
        return 0x02000000 | int(stem[3:], 16)
    return 0x01000000 | int(stem[2:], 16)


def _pack_images(game, pack_id):
    """[sha1 of each texture] of a pack's HD copy (its first copy without one)."""
    from .structs.pack import Pack
    rels = game.pack_files(pack_id)
    if not rels:
        raise ArcError(f"texture pack {pack_id:08x} is not in the game folder")
    pack = Pack.from_bytes(game.payload(rels[0]))
    pack._read()
    return [sha1_hex(bytes(e.data.raw_data)) for e in pack.file_entries]


def parts_from_installed_mod(game, model_rel):
    """{entry name ('pl0b_013.bin')} of the model in the game folder that
    differ from the game's original: what a mod installed through Fluffy
    changed. Imported over that mod and left alone in Blender, such a part
    is still the mod's - Export must write it, not leave it out as unedited
    (the package gave Mercenaries Ada her gloves back, 07/12/2026)."""
    if not model_rel.lower().endswith(".udas"):
        return set()
    base = os.path.join(game.bio4, model_rel.replace("/", os.sep))
    live = next((p for p in (base + ".lfs", base) if os.path.isfile(p)), None)
    original = game.locate(model_rel)
    if live is None or original is None or os.path.normcase(live) == os.path.normcase(original):
        return set()
    stem = os.path.basename(model_rel).split(".")[0].lower()
    mine = udas_entries(_decoded_file(live))
    game_s = udas_entries(game.payload(model_rel))
    return {f"{stem}_{i:03d}.{kind.lower()}" for i, (kind, data) in enumerate(mine)
            if i >= len(game_s) or game_s[i][1] != data}


def carry_installed_textures(exported, model_rel, game):
    """(exported, note): the textures the exported .tpl files name past the
    end of the game's pack, which the export does not write, added from the
    pack in the game folder.

    Imported while a mod that added textures is installed (Fluffy), the
    model's images are that mod's; unchanged since import, the export names
    their indices and writes nothing, and the package only worked on top of
    that mod (RE2 Ada mod v3, 07/12/2026). The indices are carried with no
    gap from the game's last one. One no copy holds stops the export."""
    from .tpl_io import read_tpl
    named = {}
    for name, data in exported:
        if name.lower().endswith(".tpl"):
            for s in read_tpl(data)[1]:
                if s.pack_id:
                    named[s.pack_id] = max(named.get(s.pack_id, -1), s.texture_id)
    written = {name.rpartition("/")[2].lower().rsplit(".", 1)[0] for name, _ in exported}
    out, carried = list(exported), []
    for pack_id, last in sorted(named.items()):
        rels = game.pack_files(pack_id)
        if not rels:
            continue
        count = min(len(pack_info(game.payload(r))[1]) for r in rels)
        wanted = [i for i in range(count, last + 1) if f"{pack_id:08x}_{i:03d}" not in written]
        if not wanted:
            continue
        live = os.path.join(game.bio4, rels[0].replace("/", os.sep))
        payload = _decoded_file(live)
        have = len(pack_info(payload)[1])
        if wanted[-1] >= have:
            raise ArcError(
                f"{model_rel} names texture {wanted[-1]} of pack {pack_id:08x}, which neither the game "
                f"({count} textures) nor the pack in the game folder ({have}) has: it would "
                f"crash the game. Install the mod the model was imported with, or re-point "
                f"the material at a texture the model has, then export again.")
        for i in wanted:
            data = _original_entry("pack", rels[0], payload, i, {})
            ext = "dds" if data[:4] == b"DDS " else "tga"
            out.append((f"{pack_id:08x}_{i:03d}.{ext}", data))
            carried.append((pack_id, i))
    if not carried:
        return exported, None
    ids = sorted({p for p, _ in carried})
    spans = ", ".join(f"{p:08x} {min(i for q, i in carried if q == p)}-{max(i for q, i in carried if q == p)}"
                      for p in ids)
    return out, (f"textures {spans} came from the mod installed when the model was imported: "
                 f"the package carries them")


def localize_new_textures(exported, model_rel, game):
    """localize_textures for the slots an edit brought in: a slot on another
    pack that the game's own .tpl already has (where the game means it) stays.

    Replace with selection of a part imported from another model (Separate
    Ways Ada's hands on Mercenaries Ada) keeps that model's image binding, a
    slot on its pack (01000016) - which Mercenaries never opens."""
    from .tpl_io import read_tpl
    if not model_rel.lower().endswith(".udas") or not game.exists(model_rel):
        return exported
    stem = os.path.basename(model_rel).split(".")[0].lower()
    shipped = {}
    for i, (kind, data) in enumerate(udas_entries(game.payload(model_rel))):
        if kind == "TPL":
            shipped[f"{stem}_{i:03d}.tpl"] = {(s.pack_id, s.texture_id) for s in read_tpl(data)[1]}
    own = _model_pack_id(model_rel)

    def keep(name, s):
        return (s.pack_id, s.texture_id) in shipped.get(name.lower(), ())

    def brought_in(name, data):
        base = name.rpartition("/")[2]
        return base.lower().endswith(".tpl") and any(
            s.pack_id not in (0, own) and not keep(base, s) for s in read_tpl(data)[1])

    # Nothing brought in (an enemy whose textures live on another pack id
    # by design): leave the export alone, without opening any pack.
    if not any(brought_in(name, data) for name, data in exported):
        return exported
    return localize_textures(exported, model_rel, game, keep=keep)


def localize_textures(exported, model_rel, game, extra=None, keep=None):
    """`exported` (a model's entries and pack textures, as albam names them)
    with every .tpl slot on another pack moved onto the model's own pack.

    A gameplay part made from a cutscene part names the scene's pack, which
    gameplay never loads (a pack is opened by the model's id only). Each such
    image goes into the model's pack - the index it already has there, or
    appended once, numbered after the pack and after the new textures the
    export already holds. `extra` is {(pack id, index): bytes} for images not
    in the game yet (new textures of the cutscene edit)."""
    from .tpl_io import TplSlot, build_tpl, read_tpl
    extra = extra or {}
    own = _model_pack_id(model_rel)
    own_hex = f"{own:08x}"
    images = _pack_images(game, own)
    next_index = len(images)
    for name, _data in exported:
        head, _, rest = name.rpartition("/")[2].partition("_")
        digits = rest.split(".", 1)[0]
        if head.lower() == own_hex and digits.isdigit():
            next_index = max(next_index, int(digits) + 1)
    added, out = {}, []
    by_pack = {}

    def foreign(pack_id, index):
        if (pack_id, index) in extra:
            return extra[(pack_id, index)]
        if pack_id not in by_pack:
            rels = game.pack_files(pack_id)
            by_pack[pack_id] = (rels[0], game.payload(rels[0])) if rels else None
        if by_pack[pack_id] is None:
            return None
        rel, payload = by_pack[pack_id]
        return _original_entry("pack", rel, payload, index, {})

    for name, data in exported:
        if not name.lower().endswith(".tpl"):
            out.append((name, data))
            continue
        magic, slots = read_tpl(data)
        new_slots = []
        for s in slots:
            kept = s.pack_id in (0, own) or (keep is not None and keep(name.rpartition("/")[2], s))
            image = None if kept else foreign(s.pack_id, s.texture_id)
            if image is None:
                new_slots.append(s)
                continue
            digest = sha1_hex(image)
            if digest in images:
                index = images.index(digest)
            elif digest in added:
                index = added[digest]
            else:
                index = added[digest] = next_index
                next_index += 1
                out.append((f"{own_hex}_{index:03d}.{_texture_extension(image)}", image))
            new_slots.append(TplSlot(s.info, own, index))
        out.append((name, build_tpl(magic, new_slots)))
    return out


def sync_sibling_tpls(exported, model_rel, game):
    """`exported` plus the shorter sibling of every grown .tpl, grown the same
    way: a .tpl of the model whose slots name the same images as the first
    slots of the grown one's original gets filler slots (its own first) up
    to that original's length, then the grown one's new slots.

    Ashley's head has a 4-slot .tpl and a 7-slot one starting with the same
    4 images; which one the game draws the face with depends on the file
    (pl05 or pl15), so new face textures must sit at the same slots in both."""
    from .tpl_io import build_tpl, read_tpl
    stem = os.path.basename(model_rel).split(".")[0].lower()
    entries = udas_entries(game.payload(model_rel))
    images = _pack_images(game, _model_pack_id(model_rel))

    def sig(slots):
        return [images[s.texture_id] if s.texture_id < len(images) else (s.pack_id, s.texture_id)
                for s in slots]

    out = list(exported)
    names = {n.lower() for n, _d in exported}
    for name, data in exported:
        head, _, digits = name.lower().rsplit(".", 1)[0].rpartition("_")
        if head != stem or not name.lower().endswith(".tpl") or not digits.isdigit():
            continue
        index = int(digits)
        _m, original = read_tpl(entries[index][1])
        magic, grown = read_tpl(data)
        n = len(original)
        ids = [(s.pack_id, s.texture_id) for s in grown[:n]]
        if len(grown) <= n or ids != [(s.pack_id, s.texture_id) for s in original]:
            continue
        for j, (ext, other) in enumerate(entries):
            sibling_name = f"{stem}_{j:03d}.tpl"
            if j == index or ext != "TPL" or sibling_name in names:
                continue
            _m2, slots = read_tpl(other)
            if not slots or len(slots) > n or sig(slots) != sig(original[:len(slots)]):
                continue
            synced = slots + [slots[0]] * (n - len(slots)) + grown[n:]
            out.append((sibling_name, build_tpl(magic, synced)))
            names.add(sibling_name)
    return out


def add_twin(arc, src_rel, twin_rel, game, fills=None):
    """Also apply `arc`'s edit of the model archive `src_rel` to `twin_rel`,
    a second copy of the same model with a texture pack of its own (Pop Star
    Ashley ships as pl05 and pl15: the same meshes byte for byte, the same
    images in another order). Returns the targets the twin has no copy of.

    A .bin goes to every twin entry with the same original bytes; a .tpl to
    the twin .tpl naming the same images, its slots pointing at the twin's
    pack - the same image there, or a new texture appended to it as well.

    `fills` ({twin index: source index}) names parts only the twin has that
    take the edit of a source part: pl15_010, a hand pose pl05 lacks, is
    pl05_014's mesh posed otherwise."""
    from .tpl_io import TplSlot, build_tpl, read_tpl
    src_pack, twin_pack = _model_pack_id(src_rel), _model_pack_id(twin_rel)
    src_images, twin_images = _pack_images(game, src_pack), _pack_images(game, twin_pack)
    src_entries = udas_entries(game.payload(src_rel))
    twin_entries = udas_entries(game.payload(twin_rel))
    twin_base = sha256_hex(game.payload(twin_rel))

    def signature(data, images):
        return [images[s.texture_id] if s.texture_id < len(images) else None for s in read_tpl(data)[1]]

    def twin_indices(index):
        ext, data = src_entries[index]
        if ext == "TPL":
            sig = signature(data, src_images)
            return [j for j, (e, d) in enumerate(twin_entries)
                    if e == "TPL" and signature(d, twin_images) == sig]
        return [j for j, (e, d) in enumerate(twin_entries) if e == ext and d == data]

    def retarget(data):
        magic, slots = read_tpl(data)
        out = []
        for s in slots:
            if s.pack_id == src_pack:
                tid = s.texture_id
                if tid < len(src_images):
                    tid = twin_images.index(src_images[tid]) if src_images[tid] in twin_images else tid
                s = TplSlot(s.info, twin_pack, tid)
            out.append(s)
        return build_tpl(magic, out)

    skipped = []
    src_hex, twin_hex = f"{src_pack:08x}", f"{twin_pack:08x}"
    for b in list(arc.bindings):
        kind, rel, index = parse_target(b.target)
        data = arc.blobs[b.blob]
        if kind == "udas" and rel == src_rel:
            matches = twin_indices(index) if b.op == "replace" and index < len(src_entries) else []
            if b.op == "replace":
                matches += [j for j, i in (fills or {}).items() if i == index and j < len(twin_entries)]
            if not matches:
                skipped.append(b.target)
                continue
            if _is_tpl(data):
                data = retarget(data)
            for j in matches:
                arc.bind(make_target("udas", twin_rel, j), "replace", data, contexts=b.contexts,
                         base_sha256=twin_base, label=f"{os.path.basename(twin_rel).split('.')[0]}_{j:03d}")
        elif kind == "pack" and os.path.basename(rel).lower().startswith(src_hex):
            twin_pack_rel = rel.replace(os.path.basename(rel)[:8], twin_hex)
            if b.op == "replace" and index < len(src_images) and src_images[index] in twin_images:
                index = twin_images.index(src_images[index])
            elif b.op != "append":
                skipped.append(b.target)
                continue
            if not game.exists(twin_pack_rel):
                skipped.append(b.target)
                continue
            arc.bind(make_target("pack", twin_pack_rel, index), b.op, data, contexts=b.contexts,
                     base_sha256=sha256_hex(game.payload(twin_pack_rel)), ext=b.ext, label=b.label)
    return skipped


def add_layout_twin(arc, src_rel, twin_rel, layout_rel, keep, game):
    """Also apply `arc`'s edit of `src_rel` to `twin_rel`, a copy of the same
    outfit with meshes and images of its own, laid out like `layout_rel` (a
    byte copy of `src_rel`): Ashley's pl21 next to pl01, laid out like pl11.

    Each edited mesh replaces the twin's entry at the place the layout copy
    keeps it, except the entries in `keep` (pl21's face, rigged to its own
    facial animations: another face makes it grimace). The copied meshes come
    with the source's .tpl files - edited or not - retargeted to the twin's
    pack, the source's images appended there when the twin has only its own
    variants of them. Returns the targets the twin gets nothing for."""
    from .tpl_io import TplSlot, build_tpl, read_tpl
    src_pack, twin_pack = _model_pack_id(src_rel), _model_pack_id(twin_rel)
    layout_pack = _model_pack_id(layout_rel)
    src_images, twin_images = _pack_images(game, src_pack), _pack_images(game, twin_pack)
    layout_images = _pack_images(game, layout_pack)
    src_entries = udas_entries(game.payload(src_rel))
    layout_entries = udas_entries(game.payload(layout_rel))
    twin_entries = udas_entries(game.payload(twin_rel))
    twin_base = sha256_hex(game.payload(twin_rel))
    stem = os.path.basename(twin_rel).split(".")[0]

    def place(index):
        ext, data = src_entries[index]
        if ext == "TPL":
            sig = [src_images[s.texture_id] if s.texture_id < len(src_images) else None
                   for s in read_tpl(data)[1]]
            found = [j for j, (e, d) in enumerate(layout_entries) if e == "TPL" and
                     [layout_images[s.texture_id] if s.texture_id < len(layout_images) else None
                      for s in read_tpl(d)[1]] == sig]
        else:
            found = [j for j, (e, d) in enumerate(layout_entries) if e == ext and d == data]
        return [j for j in found if j < len(twin_entries) and twin_entries[j][0] == ext]

    edited = {}
    added = {}                                   # source pack index -> image the arc gives it
    skipped = []
    for b in arc.bindings:
        kind, rel, index = parse_target(b.target)
        if kind == "udas" and rel == src_rel:
            if b.op == "replace" and index < len(src_entries):
                edited[index] = arc.blobs[b.blob]
            else:
                skipped.append(b.target)
        elif kind == "pack" and os.path.basename(rel).lower().startswith(f"{src_pack:08x}"):
            added.setdefault(index, arc.blobs[b.blob])

    meshes = {}
    for index, data in edited.items():
        if src_entries[index][0] == "TPL":
            continue
        places = [j for j in place(index) if j not in keep]
        if not places:
            skipped.append(make_target("udas", src_rel, index))
        for j in places:
            meshes[j] = data
    if not meshes:
        return skipped + [make_target("udas", src_rel, i) for i in edited if src_entries[i][0] == "TPL"]

    copies = game.pack_files(twin_pack)
    appended = {}

    def twin_texture(tid):
        image = src_images[tid] if tid < len(src_images) else None
        if tid in added:
            data = added[tid]
            if image is not None and image in twin_images:
                j = twin_images.index(image)
                for rel in copies:
                    arc.bind(make_target("pack", rel, j), "replace", data,
                             base_sha256=sha256_hex(game.payload(rel)), label=f"{twin_pack:08x}_{j:03d}")
                return j
        elif image is None:
            return tid
        elif image in twin_images:
            return twin_images.index(image)
        else:
            data = _pack_image_bytes(game, src_pack, tid)
        key = ("new", tid) if tid in added else image
        if key not in appended:
            j = len(twin_images) + len(appended)
            appended[key] = j
            for rel in copies:
                arc.bind(make_target("pack", rel, j), "append", data,
                         base_sha256=sha256_hex(game.payload(rel)),
                         ext=_texture_extension(data), label=f"{twin_pack:08x}_{j:03d}")
        return appended[key]

    for j, data in sorted(meshes.items()):
        arc.bind(make_target("udas", twin_rel, j), "replace", data,
                 base_sha256=twin_base, label=f"{stem}_{j:03d}")
    for index, (ext, original) in enumerate(src_entries):
        if ext != "TPL":
            continue
        magic, slots = read_tpl(edited.get(index, original))
        slots = [TplSlot(s.info, twin_pack, twin_texture(s.texture_id)) if s.pack_id == src_pack else s
                 for s in slots]
        for j in place(index):
            arc.bind(make_target("udas", twin_rel, j), "replace", build_tpl(magic, slots),
                     base_sha256=twin_base, label=f"{stem}_{j:03d}")
    return skipped


def _pack_image_bytes(game, pack_id, index):
    from .structs.pack import Pack
    pack = Pack.from_bytes(game.payload(game.pack_files(pack_id)[0]))
    pack._read()
    return bytes(pack.file_entries[index].data.raw_data)


# ------------------------------------------------------------- bake
@dataclass
class BakeReport:
    outputs: dict = field(default_factory=dict)     # rel (no .lfs) -> bytes
    warnings: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    skipped: list = field(default_factory=list)


def bake(arcs, game, check_base=True):
    """Apply packages to the original game files, lowest priority first.

    Returns a BakeReport whose `outputs` are the finished files, as loose
    payloads named by their path relative to BIO4 without ".lfs" (the game
    loads a loose file once its .lfs is out of the way). Packages touching
    the same target: the later one wins and the clash is reported. Packages
    appending textures to the same pack: later ones are renumbered after the
    earlier ones' appends, and their .tpl blobs are rewritten to match.
    """
    report = BakeReport()
    entry_cache = {}
    per_file = {}   # (kind, rel) -> {index_or_None: (op, data, ext, arc_name)}
    append_shift = {}   # pack_id -> number of textures already appended

    for order, arc in enumerate(arcs):
        name = arc.meta.get("name") or arc.meta.get("id") or f"package {order}"
        errors, warns = validate_arc(arc)
        if errors:
            raise ArcError(f"{name}: " + "; ".join(errors))
        report.warnings.extend(f"{name}: {w}" for w in warns)

        bindings = [b for b in arc.bindings if parse_target(b.target)[0] in ADAPTERS]
        report.skipped.extend(f"{name}: {b.target}" for b in arc.bindings if b not in bindings)

        # Texture renumbering for packs this package appends to: its new
        # textures go right after the original's last one (after earlier
        # packages' appends), in their order, with no gaps - whatever numbers
        # the export gave them. An export made while a mod had already grown
        # the pack numbered them after the mod's (e.g. 33, 34 on a pack of 29),
        # which the pack cannot hold; the .tpl blobs are rewritten to match.
        remap = {}   # pack_id -> {old index: new index}
        appended = {}   # pack_id -> (original count, {old indices})
        for b in bindings:
            kind, rel, index = parse_target(b.target)
            if kind == "pack" and b.op == "append":
                pack_id, extensions = pack_info(game.payload(rel))
                appended.setdefault(pack_id, (len(extensions), set()))[1].add(index)
        for pack_id, (count, olds) in appended.items():
            first = count + append_shift.get(pack_id, 0)
            remap[pack_id] = {old: first + rank for rank, old in enumerate(sorted(olds))}
            append_shift[pack_id] = append_shift.get(pack_id, 0) + len(olds)
        renumbered = {p: m for p, m in remap.items() if any(o != n for o, n in m.items())}

        for b in bindings:
            kind, rel, index = parse_target(b.target)
            original = game.payload(rel)
            if check_base and b.base_sha256 and sha256_hex(original) != b.base_sha256:
                raise ArcError(f"{name}: {rel} in this install is not the file the package was "
                               f"made for (different game version, or already modified)")
            if check_base and b.original_sha1 and b.op == "replace":
                current = _original_entry(kind, rel, original, index, entry_cache)
                if current is None or sha1_hex(current) != b.original_sha1:
                    raise ArcError(f"{name}: {b.target} in this install is not what the package "
                                   f"was made to replace (different game version, or modified)")
            data = arc.blobs[b.blob]
            if kind == "pack" and b.op == "append":
                pack_id, _ = pack_info(original)
                index = remap[pack_id][index]
            if kind in ("udas", "evd", "dat") and _is_tpl(data) and renumbered:
                data = _remap_tpl(data, renumbered)
            slot = per_file.setdefault((kind, rel), {})
            key = index
            if b.op == "append" and kind == "udas":
                key = ("append", order, index)
            if key in slot and slot[key][3] != name:
                report.conflicts.append(f"{b.target}: {slot[key][3]} overridden by {name}")
            slot[key] = (b.op, data, b.ext, name)

    for (kind, rel), slot in per_file.items():
        original = game.payload(rel)
        ops = []
        udas_count = len(udas_entries(original)) if kind == "udas" else 0
        next_append = udas_count
        for key, (op, data, ext, _name) in sorted(slot.items(), key=lambda kv: str(kv[0])):
            if kind == "udas" and op == "append":
                ops.append((next_append, op, data, ext))
                next_append += 1
            else:
                ops.append((key, op, data, ext))
        report.outputs[rel] = ADAPTERS[kind].apply(original, ops)
    _check_tpl_slots(report.outputs, game)
    _check_meshes(report.outputs, game)
    return report


# What a character's model archive (decompressed) may weigh. Measured in game
# on Ada's Separate Ways model (pl16) with a new body at several sizes:
# 1.85 MB played fine - knife, checkpoint restart; 2.04 MB and 2.39 MB loaded
# but 2.39 MB sank Ada into the floor on drawing the knife and crashed on a
# checkpoint restart (more memory asked for, none left); 2.58, 3.19 and 5.02
# MB crashed on load. The heaviest the game ships is 1.90 MB (pl0b). The
# engine keeps a fixed memory budget per character; modders report memory
# patches that raise it.
LARGEST_SHIPPED_MODEL_MB = 1.9
TESTED_SAFE_MODEL_MB = 1.85
CRASHED_MODEL_MB = 2.39


# What Leon's own texture pack may weigh in his campaign (decompressed).
# Measured in game on the no-jacket costume (pl08, pack 01000008, shipped at
# 2.86 MB): new textures in the HD pack at 3.0, 4.95 and 7.05 MB opened the
# inventory; at 11.2 MB (8 new 1024x1024) opening it crashed the game - the
# 4 GB patch and the Companion DLL do not raise this. The SD budget is the SD
# pack that shipped with the 7.05 MB one (1.35 MB). Ada's 10.3 MB pack plays
# in Separate Ways, which keeps its memory differently.
LEON_CAMPAIGN_PACK_IDS = frozenset((0x01000000, 0x01000008, 0x01000009, 0x01000010, 0x01000019))
LEON_PACK_BUDGET_MB = {"ImagePackHD": 7.0, "ImagePack": 1.35}


def _halve_dds(data):
    """`data` (a DXT DDS) without its largest mip, or None when it has no
    smaller one to fall back to."""
    fourcc = data[84:88]
    height, width = struct.unpack_from("<II", data, 12)
    mips = struct.unpack_from("<I", data, 28)[0]
    if fourcc not in (b"DXT1", b"DXT3", b"DXT5") or mips < 2 or min(width, height) < 8:
        return None
    block = 8 if fourcc == b"DXT1" else 16
    top = max(1, width // 4) * max(1, height // 4) * block
    width, height = width // 2, height // 2
    head = bytearray(data[:128])
    struct.pack_into("<III", head, 12, height, width, max(1, width // 4) * max(1, height // 4) * block)
    struct.pack_into("<I", head, 28, mips - 1)
    return bytes(head) + data[128 + top:]


def fit_texture_budget(outputs, game):
    """Halve the new textures of Leon's campaign packs in `outputs`, largest
    first, until each pack weighs what his inventory held in game (see
    LEON_PACK_BUDGET_MB). Textures the game shipped are left alone. Returns
    notes saying what was reduced."""
    from .archive import _assemble_pack, _build_pack_entry
    from .structs.pack import Pack
    notes = []
    for rel in sorted(outputs):
        folder = rel.replace("\\", "/").split("/", 1)[0]
        if folder not in LEON_PACK_BUDGET_MB or ".pack" not in rel.lower():
            continue
        payload = outputs[rel]
        pack_id = struct.unpack_from("<I", payload)[0]
        budget = int(LEON_PACK_BUDGET_MB[folder] * 1e6)   # MB as measured: 10**6 bytes
        if pack_id not in LEON_CAMPAIGN_PACK_IDS or len(payload) <= budget:
            continue
        pack = Pack.from_bytes(payload)
        pack._read()
        entries = list(pack.file_entries)
        datas = [bytes(e.data.raw_data) for e in entries]
        try:
            shipped = [] if not game.exists(rel) else pack_info(game.payload(rel))[1]
        except Exception:
            shipped = []
        original = {}
        if shipped:
            base = Pack.from_bytes(game.payload(rel))
            base._read()
            original = {i: bytes(e.data.raw_data) for i, e in enumerate(base.file_entries)}
        new = [i for i, d in enumerate(datas) if d[:4] == b"DDS " and original.get(i) != d]
        halved = {}
        while len(payload) > budget:
            candidates = [(len(datas[i]), i) for i in new if _halve_dds(datas[i]) is not None]
            if not candidates:
                break
            _size, i = max(candidates)
            datas[i] = _halve_dds(datas[i])
            halved[i] = halved.get(i, 0) + 1
            bodies = [(_build_pack_entry(e, d), True) for e, d in zip(entries, datas)]
            payload = _assemble_pack(pack_id, bodies)
        if halved:
            outputs[rel] = payload
            fits = "" if len(payload) <= budget else " (still over: reduce the textures by hand)"
            notes.append(f"{rel}: {len(halved)} new textures reduced to fit Leon's "
                         f"{LEON_PACK_BUDGET_MB[folder]} MB texture budget, now "
                         f"{len(payload) / 1e6:.2f} MB - his inventory crashed the game "
                         f"with a larger pack{fits}")
    return notes


def heavy_models(outputs):
    """[(rel, MB)] for model archives in `outputs` heavier than the
    heaviest measured to load - a warning, not a refusal: memory patches
    exist."""
    heavy = []
    for rel, payload in outputs.items():
        if rel.lower().startswith("em/") and rel.lower().endswith(".udas"):
            size = len(payload) / (1024 * 1024)
            if size > TESTED_SAFE_MODEL_MB + 0.05:
                heavy.append((rel, size))
    return heavy


def geometry_budget(rel, payload, game):
    """How much of the edited parts' geometry to keep for `payload` (an
    edited model archive) to weigh what loaded in game: (fraction kept of
    the edited parts' bytes, MB those parts take now). None when it fits
    or nothing was edited."""
    size = len(payload) / (1024 * 1024)
    if size <= TESTED_SAFE_MODEL_MB:
        return None
    original = udas_entries(game.payload(rel))
    edited = sum(len(d) for i, (e, d) in enumerate(udas_entries(payload))
                 if i >= len(original) or original[i][1] != d)
    if not edited:
        return None
    edited_mb = edited / (1024 * 1024)
    room = TESTED_SAFE_MODEL_MB - (size - edited_mb)
    return max(room, 0.0) / edited_mb, edited_mb


def _texture_slots_of(parsed_bin):
    """Every .tpl slot a parsed .bin's materials address."""
    return [s for m in parsed_bin.materials
            for s in (m.diffuse_map, m.bump_map, m.opacity_map, m.custom_specular_map)
            if s != 255]


def _check_meshes(outputs, game):
    """Refuse model parts the game would crash on: a skinned part whose bone
    table came out empty (Leon's first replaced body crashed on a shrunk
    one; an export of Ada's body wrote none at all), or one whose materials
    address more texture slots than any .tpl of its archive has - the slot
    count a part states (num_tpl) is not checked: the game does not read it."""
    from .tpl_io import read_tpl
    from .structs.re4_uhd_bin import Re4UhdBin
    for rel, payload in outputs.items():
        if not rel.lower().endswith(".udas"):
            continue
        entries = udas_entries(payload)
        original = udas_entries(game.payload(rel))
        tpl_sizes = {len(read_tpl(d)[1]) for e, d in entries if e.upper() == "TPL"}
        for i, (ext, data) in enumerate(entries):
            if ext.upper() != "BIN" or i >= len(original) or original[i][1] == data:
                continue
            try:
                b = Re4UhdBin.from_bytes(data)
                b._read()
                o = Re4UhdBin.from_bytes(original[i][1])
                o._read()
            except Exception:
                continue   # not a mesh .bin
            name = f"{rel} entry {i:03d}"
            if len(o.bones) and not len(b.bones):
                raise ArcError(
                    f"{name} was exported with no bones (the game's had {len(o.bones)}): it would "
                    f"crash the game. The new mesh is probably not weighted to the character's "
                    f"armature - use Replace with selection, or Transfer skinweights, then export again.")
            # Every (bone id, parent) entry of the game's table must still be
            # there: Ada's pl16_010 lists bone 9 twice, once as a root, and an
            # export that took another part's record re-parented it - a crash.
            from collections import Counter
            have = Counter((bn.bone_id, bn.parent) for bn in b.bones)
            for (bone_id, parent), n in Counter((bn.bone_id, bn.parent) for bn in o.bones).items():
                if have[(bone_id, parent)] < n:
                    raise ArcError(
                        f"{name}: its bone table no longer has bone {bone_id} with parent "
                        f"{parent} as the game's does - the skeleton would break and crash the game. "
                        f"A mesh in the part probably carries another part's record; export again "
                        f"with albam 0.5.0+re4uhd.23 or later.")
            used = _texture_slots_of(b)
            # A part the game itself draws past its archive's .tpl draws
            # another model's: the hands inside Ada's weapons use her body
            # .tpl's glove (slot 6 of wep38, whose own .tpl has 2 slots).
            designed = max(_texture_slots_of(o), default=-1)
            if used and tpl_sizes and max(used) >= max(tpl_sizes) and max(used) > designed:
                raise ArcError(
                    f"{name} uses texture slot {max(used)}, but the largest .tpl of the archive has "
                    f"{max(tpl_sizes)} slots: it would crash the game. Parts exported one at a "
                    f"time can disagree about a .tpl they share (one exported before it changed): "
                    f"export every part of the model again, then Export Character ARC.")
            # num_tpl (the slot count a part states) is not checked: only
            # albam's import reads it, to pair a part with its .tpl. The game
            # does not - Leon's face ran stating 3 slots of a .tpl grown to 5,
            # and parts exported one at a time state the count as it was then.


def _check_tpl_slots(outputs, game):
    """Refuse a result whose .tpl names a texture its pack does not have:
    the game crashes loading the model (a new model with the old pack did
    exactly that). Packs not in the install are not checked."""
    from .tpl_io import read_tpl
    counts = {}

    def count(pack_id):
        if pack_id not in counts:
            sizes = [len(pack_info(outputs.get(rel) or game.payload(rel))[1])
                     for rel in game.pack_files(pack_id)]
            counts[pack_id] = min(sizes) if sizes else None
        return counts[pack_id]

    for rel, payload in outputs.items():
        if not rel.lower().endswith(".udas"):
            continue
        for i, (ext, data) in enumerate(udas_entries(payload)):
            if ext.upper() != "TPL":
                continue
            for slot in read_tpl(data)[1]:
                n = count(slot.pack_id)
                if n is not None and slot.texture_id >= n:
                    raise ArcError(
                        f"{rel} entry {i:03d} (.tpl) uses texture {slot.texture_id} of pack "
                        f"{slot.pack_id:08x}, which has {n}: the game would crash. Re-import the "
                        f"model from the original game files and export again.")


# ------------------------------------------------------------- Fluffy Mod Manager
def fmm_modinfo(meta, screenshot=None):
    """modinfo.ini text in Fluffy Mod Manager's key=value form."""
    lines = [f"name={meta.get('name', '')}",
             f"version={meta.get('version', '')}",
             f"description={(meta.get('description') or '').replace(chr(10), ' ')}",
             f"author={meta.get('author', '')}"]
    if screenshot:
        lines.append(f"screenshot={screenshot}")
    return "\n".join(lines) + "\n"


def fmm_mod_dir(arc_path, mod_name):
    """The Fluffy mod folder written next to a package: <folder of the .arc>/<mod name>.
    No wrapper folder - Fluffy takes every folder in Games/RE4/Mods as a mod and
    installs its contents relative to the game root, so the .arc can be saved
    straight into Mods and the mod shows up ready to install."""
    stem = os.path.splitext(os.path.basename(arc_path))[0]
    safe = "".join("_" if c in '<>:"/\\|?*' else c for c in (mod_name or "").strip()).rstrip(". ")
    if not safe or safe.lower() == os.path.basename(arc_path).lower():
        safe = f"{stem} mod"   # never the .arc's own name: that path is the package file
    return os.path.join(os.path.dirname(os.path.abspath(arc_path)), safe)


def compress_lfs_files(payloads, compress=True, workers=None):
    """{key: .lfs bytes} for {key: payload}.

    The LZX encoder is pure Python, about 0.14 s per 64 KB chunk: a gun's
    export touching 31 files spent 150 s of its 230 compressing them one
    after another (09/12/2026). With more than one file to compress, each
    goes to a child process of its own (chararc_cli.py lfs-compress), up to
    `workers` at once; the output is byte for byte what compressing here
    gives, and a file a child failed on is compressed here."""
    import subprocess
    import sys
    import tempfile
    from .lfs_decompress import xcompress_compress_re4hd
    if not compress or len(payloads) < 2:
        return {k: xcompress_compress_re4hd(v, compress=compress) for k, v in payloads.items()}
    keys = list(payloads)
    workers = max(1, min(workers or (os.cpu_count() or 2) - 1, len(keys)))
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chararc_cli.py")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = {}
    with tempfile.TemporaryDirectory(prefix="albam-lfs-") as folder:
        jobs = []
        # largest first, so the long ones do not start last
        for n, key in enumerate(sorted(keys, key=lambda k: -len(payloads[k]))):
            raw, out = os.path.join(folder, f"{n}.raw"), os.path.join(folder, f"{n}.lfs")
            with open(raw, "wb") as f:
                f.write(payloads[key])
            jobs.append((key, raw, out))
        queue, running = list(jobs), []
        while queue or running:
            while queue and len(running) < workers:
                _key, raw, out = queue.pop(0)
                running.append(subprocess.Popen([sys.executable, script, "lfs-compress", raw, out],
                                                env=env, creationflags=flags, close_fds=True,
                                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            running[0].wait()
            running = [p for p in running if p.poll() is None]
        for key, _raw, out in jobs:
            if os.path.isfile(out):
                with open(out, "rb") as f:
                    done[key] = f.read()
    for key in keys:                # a child that failed: compress here, and see why
        if key not in done:
            done[key] = xcompress_compress_re4hd(payloads[key])
    return {key: done[key] for key in keys}


def write_fmm_mod(outputs, game, meta, out_dir, screenshot_path=None, compress=True, progress=None):
    """A Fluffy Mod Manager mod folder from baked `outputs` ({rel: payload}).

    FMM installs by overwriting game files (keeping backups), with paths
    relative to the game root - so every file is written under BIO4/ with the
    exact name the install has: X.lfs when the shipped file is compressed
    (the game prefers it over a loose X, see the E1 trace), plain X when it
    ships loose. Returns [written relative paths].
    """
    if os.path.isdir(out_dir) and os.listdir(out_dir) and \
            not os.path.isfile(os.path.join(out_dir, "modinfo.ini")):
        raise ArcError(f"{out_dir} already exists and is not a Fluffy mod folder (no modinfo.ini); "
                       f"pick another mod name or folder")
    import shutil
    import tempfile
    # Compressing the packs takes seconds; installing a half-written mod
    # (new model, old HD pack without its new textures) crashes the game.
    # So the mod is built in a staging folder outside Mods - which Fluffy
    # scans - and only moved in once complete, modinfo.ini last.
    staging = tempfile.mkdtemp(prefix="albam-fmm-")
    try:
        written = []
        as_lfs = {}
        for rel in outputs:
            shipped = game.locate(rel)
            as_lfs[rel] = shipped is None or shipped.lower().endswith(".lfs")
        packed = compress_lfs_files({rel: p for rel, p in outputs.items() if as_lfs[rel]}, compress=compress)
        for n, (rel, payload) in enumerate(sorted(outputs.items())):
            data = packed[rel] if as_lfs[rel] else payload
            rel_out = "BIO4/" + rel + (".lfs" if as_lfs[rel] else "")
            path = os.path.join(staging, *rel_out.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
            written.append(rel_out)
            if progress:
                progress(n + 1, len(outputs), rel_out)
        screenshot = None
        if screenshot_path and os.path.isfile(screenshot_path):
            screenshot = "screenshot" + os.path.splitext(screenshot_path)[1].lower()
            shutil.copyfile(screenshot_path, os.path.join(staging, screenshot))

        os.makedirs(out_dir, exist_ok=True)
        # A re-export overwrites the same mod folder: game files an earlier
        # export wrote but this one does not would otherwise stay behind and
        # be installed with it. Only the BIO4 tree and the files this writes
        # are cleared - anything else the modder put in the folder is kept.
        stale = os.path.join(out_dir, "BIO4")
        if os.path.isdir(stale):
            shutil.rmtree(stale)
        for name in os.listdir(out_dir):
            if name.lower() == "modinfo.ini" or name.lower().startswith("screenshot."):
                os.remove(os.path.join(out_dir, name))
        if os.path.isdir(os.path.join(staging, "BIO4")):
            shutil.move(os.path.join(staging, "BIO4"), stale)
        if screenshot:
            shutil.move(os.path.join(staging, screenshot), os.path.join(out_dir, screenshot))
        with open(os.path.join(out_dir, "modinfo.ini"), "w", encoding="utf-8", newline="\r\n") as f:
            f.write(fmm_modinfo(meta, screenshot))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return written


def _original_entry(kind, rel, payload, index, cache):
    """The original bytes of one entry of a container, or None."""
    if rel not in cache:
        if kind == "evd":
            _t, ents = evd_entries(payload)
            cache[rel] = {n: payload[o:o + s] for _i, n, o, s, _z in ents}
        elif kind == "pack":
            from .structs.pack import Pack
            p = Pack.from_bytes(payload)
            p._read()
            cache[rel] = {i: bytes(e.data.raw_data) for i, e in enumerate(p.file_entries)}
        elif kind == "udas":
            cache[rel] = {i: d for i, (_e, d) in enumerate(udas_entries(payload))}
        elif kind == "dat":
            cache[rel] = {i: d for i, (_e, d) in enumerate(dat_entries(payload))}
        else:
            cache[rel] = {None: payload}
    return cache[rel].get(index)


def warm_files(game, rels):
    """Decompress the game's .lfs behind `rels` in parallel, ahead of
    reading them one by one (see lfs_cache)."""
    from . import lfs_cache
    lfs_cache.warm([path for path in (game.locate(rel) for rel in rels) if path])


def _scene_packs(game, cutscenes, source_rel):
    """Every texture pack copy the scenes' .tpl files draw from."""
    from .tpl_io import read_tpl
    packs = set()
    for rel in [c["file"] for c in cutscenes] or [source_rel]:
        _t, ents = evd_entries(game.payload(rel))
        payload = game.payload(rel)
        for _i, name, off, span, _z in ents:
            if name.lower().endswith(".tpl"):
                try:
                    packs.update(s.pack_id for s in read_tpl(payload[off:off + span])[1])
                except (struct.error, NotImplementedError):
                    continue
    return [r for p in sorted(packs) for r in game.pack_files(p)]


def build_cutscene_from_exports(meta, target, source_rel, exported, game, contexts=()):
    """A CharacterArc applying an edit of a character's cutscene parts to
    every cutscene that carries them.

    `target` is the catalog's cutscene target: its `cutscenes` list which
    .evd holds which parts, `entry_sha1` the one version of each part, and
    `texture_index` every (pack, index) holding each texture image, keyed by
    the image's sha1. `exported` is [(name, bytes)] as albam exports parts
    imported from `source_rel`: evd entries by their own path, textures as
    "<pack id>_NNN.<ext>". Edited parts are bound in every cutscene; an
    edited texture in every place holding the same original image (HD) and
    at the same index of each pack's SD copy. An edited .tpl (new or
    re-pointed texture slots) is rewritten for every scene, see
    _cutscene_tpl_bindings.
    """
    arc = CharacterArc(meta=dict(meta))
    contexts = list(contexts) or list(target.get("contexts", []))
    src_payload = game.payload(source_rel)
    _t, src_entries = evd_entries(src_payload)
    src_by_name = {n: src_payload[o:o + s] for _i, n, o, s, _z in src_entries}
    known = target.get("entry_sha1", {})
    texture_index = target.get("texture_index", {})
    cutscenes = target.get("cutscenes", [])
    new_textures = {}
    if any(n.lower().endswith(".tpl") for n, _d in exported):
        # an edited .tpl is rewritten in every scene, from its own pack
        warm_files(game, [c["file"] for c in cutscenes])
        warm_files(game, _scene_packs(game, cutscenes, source_rel))

    for name, data in exported:
        norm = name.replace("\\", "/").lstrip("/")
        if norm.lower().endswith(".tpl"):
            continue
        match = re.fullmatch(r"([0-9a-f]{8})_(\d+)\.(dds|tga)", os.path.basename(norm).lower())
        if match and norm not in src_by_name:
            pack_id, index = int(match.group(1), 16), int(match.group(2))
            if index >= _pack_count(game, pack_id):
                new_textures[(pack_id, index)] = data
                continue
        if norm in src_by_name:
            original = src_by_name[norm]
            if original == data:
                continue
            digest = sha1_hex(original)
            if known.get(norm) not in (None, digest):
                raise ArcError(f"{norm} in {source_rel} is not the version the catalog knows - "
                               f"is the install modified?")
            # a scene may carry the part under another name (`aliases`: Ada's
            # spy body is pl0c0a.bin in two island scenes, pl020a.bin elsewhere)
            targets = [(c["file"], _scene_name(c, norm)) for c in cutscenes
                       if _scene_name(c, norm) in c.get("entries", [])] or [(source_rel, norm)]
            for rel, scene_name in targets:
                arc.bind(make_target("evd", rel, scene_name), "replace", data, contexts=contexts,
                         original_sha1=digest, label=scene_name)
            continue
        match = re.fullmatch(r"([0-9a-f]{8})_(\d+)\.(dds|tga)", os.path.basename(norm).lower())
        if not match:
            raise ArcError(f"{name}: neither a part of {source_rel} nor a pack texture")
        pack_id, index = int(match.group(1), 16), int(match.group(2))
        hd = [r for r in game.pack_files(pack_id) if r.startswith("ImagePackHD")]
        if not hd:
            raise ArcError(f"{name}: texture pack {match.group(1)} is not in the game folder")
        original = _original_entry("pack", hd[0], game.payload(hd[0]), index, {})
        if original is None:
            raise ArcError(f"{name}: pack {match.group(1)} has no texture {index}")
        if original == data:
            continue
        digest = sha1_hex(original)
        places = texture_index.get(digest) or [[f"{pack_id:08x}", index]]
        for pack_hex, place_index in places:
            for rel in game.pack_files(int(pack_hex, 16)):
                arc.bind(make_target("pack", rel, place_index), "replace", data, contexts=contexts,
                         original_sha1=digest if rel.startswith("ImagePackHD") else "",
                         label=os.path.basename(norm))
    tpls = [(_entry_path(n.replace("\\", "/").lstrip("/"), src_by_name), d) for n, d in exported
            if n.lower().endswith(".tpl")]
    _cutscene_tpl_bindings(arc, tpls, src_by_name, source_rel, cutscenes, new_textures, game, contexts)
    return arc


def _entry_path(name, entries):
    """`name` as the source cutscene's entry path: a whole-character export
    names a scene .tpl by itself ("ev0100.tpl"), the .evd by its folder
    ("event/model/ev0100/ev0100.tpl"). Unchanged unless exactly one entry
    has that file name."""
    if name in entries or "/" in name:
        return name
    found = [n for n in entries if n.rsplit("/", 1)[-1].lower() == name.lower()]
    return found[0] if len(found) == 1 else name


def _scene_name(cutscene, name):
    """What one cutscene of a catalog target calls the part `name`."""
    return (cutscene.get("aliases") or {}).get(name, name)


def _pack_count(game, pack_id):
    rels = game.pack_files(pack_id)
    return len(pack_info(game.payload(rels[0]))[1]) if rels else 0


def _variant_of(name, base):
    """Whether evd entry `name` is a per-scene variant of the .tpl `base`
    (ev0101.tpl -> ev0101_r215.tpl, ev0100.tpl -> ev0100a.tpl), or it."""
    head, _, stem = base.rpartition("/")
    other_head, _, other = name.rpartition("/")
    if head != other_head or not other.lower().endswith(".tpl"):
        return False
    stem, other = stem[:-4], other[:-4]
    return other == stem or bool(re.fullmatch(re.escape(stem) + r"([a-z]|_.+)", other))


def _cutscene_tpl_bindings(arc, tpls, src_by_name, source_rel, cutscenes, new_textures, game, contexts):
    """Bind an edited cutscene .tpl in every scene carrying it or a variant.

    Each scene draws its parts from its own pack, so each scene's .tpl is
    rewritten on its own: a slot the edit left alone keeps that scene's own
    texture (a variant's wounded face stays wounded), a slot pointing at an
    image of the source pack points at the same image in the scene's pack -
    appended to it when the pack lacks it - and a new texture is appended to
    every scene pack (HD and SD, at the same index) once."""
    from .tpl_io import TplSlot, build_tpl, read_tpl
    image_cache = {}
    appended = {}   # scene pack id -> {sha1: index}

    def images(pack_id):
        if pack_id not in image_cache:
            image_cache[pack_id] = _pack_images(game, pack_id) if game.pack_files(pack_id) else []
        return image_cache[pack_id]

    def texture_bytes(pack_id, index):
        if (pack_id, index) in new_textures:
            return new_textures[(pack_id, index)]
        rels = game.pack_files(pack_id)
        if not rels:
            return None
        return _original_entry("pack", rels[0], game.payload(rels[0]), index, {})

    def place(scene_pack, data):
        digest = sha1_hex(data)
        known = images(scene_pack)
        if digest in known:
            return known.index(digest)
        added = appended.setdefault(scene_pack, {})
        if digest not in added:
            added[digest] = len(known) + len(added)
            for rel in game.pack_files(scene_pack):
                arc.bind(make_target("pack", rel, added[digest]), "append", data, contexts=contexts,
                         base_sha256=sha256_hex(game.payload(rel)), ext=_texture_extension(data),
                         label=f"{scene_pack:08x}_{added[digest]:03d}")
        return added[digest]

    for base, data in tpls:
        original = src_by_name.get(base)
        if original is None or original == data:
            continue
        magic, edited = read_tpl(data)
        _m, before = read_tpl(original)
        src_pack = before[0].pack_id if before else None
        for scene, own_base in [(c["file"], _scene_name(c, base)) for c in cutscenes] or [(source_rel, base)]:
            payload = game.payload(scene)
            _t, ents = evd_entries(payload)
            for _i, name, off, span, _z in ents:
                if not _variant_of(name, own_base):
                    continue
                try:
                    _m2, own = read_tpl(payload[off:off + span])
                except (struct.error, NotImplementedError):
                    # Pop Star Ashley's s*.evd: ev0104.tpl's table entry points
                    # at padding. Not a .tpl the game draws from: left alone.
                    continue
                scene_pack = own[0].pack_id if own else src_pack
                out = []
                for i, slot in enumerate(edited):
                    if i < len(before) and i < len(own) and slot.pack_id == before[i].pack_id \
                            and slot.texture_id == before[i].texture_id:
                        out.append(own[i])
                    elif slot.pack_id == src_pack:
                        tex = texture_bytes(src_pack, slot.texture_id)
                        if tex is None:
                            raise ArcError(f"{base}: slot {i} names texture {slot.texture_id} of pack "
                                           f"{src_pack:08x}, which neither the pack nor the export has")
                        out.append(TplSlot(slot.info, scene_pack, place(scene_pack, tex)))
                    else:
                        # another character's pack (Leon's jacket on Ashley):
                        # no scene of hers loads it, so the image goes into
                        # the scene's own pack like a new one
                        tex = texture_bytes(slot.pack_id, slot.texture_id)
                        out.append(slot if tex is None else
                                   TplSlot(slot.info, scene_pack, place(scene_pack, tex)))
                arc.bind(make_target("evd", scene, name), "replace", build_tpl(magic, out),
                         contexts=contexts, original_sha1=sha1_hex(payload[off:off + span]), label=name)


def _is_tpl(data):
    return len(data) >= 12 and struct.unpack_from("<I", data)[0] in TPL_MAGICS


def _remap_tpl(data, remap):
    from .tpl_io import TplSlot, build_tpl, read_tpl
    magic, slots = read_tpl(data)
    changed = False
    new_slots = []
    for slot in slots:
        mapping = remap.get(slot.pack_id, {})
        if slot.texture_id in mapping and mapping[slot.texture_id] != slot.texture_id:
            slot = TplSlot(slot.info, slot.pack_id, mapping[slot.texture_id])
            changed = True
        new_slots.append(slot)
    return build_tpl(magic, new_slots) if changed else data
