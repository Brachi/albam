meta:
  id: r4ca
  file-extension: arc
  endian: le
  ks-version: "0.11"
  title: RE4UHD Character Archive (albam's own container, not a game format)

doc: |
  A character package for Resident Evil 4 Ultimate HD: everything a mod
  changes about one character, in one file. The game never reads it - an
  installer (or a loader DLL) applies it to the game's own files. See
  albam/engines/cie/chararc.py, which reads and writes it, and
  docs/re4uhd-character-arc.md.

  Layout: a 64-byte header, a UTF-8 JSON manifest, a blob index of 64-byte
  entries, then the blob data. Blobs are content-addressed (SHA-256): a mesh
  written to many targets is stored once. What each blob is *for* - the
  bindings, contexts and metadata - lives in the manifest, as strings, so new
  target kinds and contexts never need a new binary layout.

  header_crc32 is the CRC-32 of the header (with this field zeroed), the
  manifest and the blob index. Each blob's SHA-256 is of its raw
  (decompressed) bytes.

seq:
  - id: header
    type: header
instances:
  manifest:
    pos: header.manifest_offset
    size: header.manifest_size
    type: str
    encoding: UTF-8
  blob_index:
    pos: header.index_offset
    type: blob_entry
    repeat: expr
    repeat-expr: header.blob_count

types:
  header:
    seq:
      - {id: magic, contents: "R4CA"}
      - {id: version, type: u2}         # 2
      - {id: flags, type: u2}           # bit 0: FULL (baked whole files), else patch
      - {id: blob_count, type: u4}
      - {id: reserved0, type: u4}
      - {id: manifest_offset, type: u8}
      - {id: manifest_size, type: u8}
      - {id: index_offset, type: u8}
      - {id: data_offset, type: u8}
      - {id: header_crc32, type: u4}
      - {id: reserved1, size: 12}

  blob_entry:
    seq:
      - {id: sha256, size: 32}
      - {id: offset, type: u8}          # relative to header.data_offset
      - {id: stored_size, type: u8}
      - {id: raw_size, type: u8}
      - {id: compression, type: u1, enum: compression}
      - {id: reserved, size: 7}
    instances:
      data:
        io: _root._io
        pos: _root.header.data_offset + offset
        size: stored_size

enums:
  compression:
    0: none
    1: zlib
