# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)

## [unreleased]

### Added

- Support for Resident Evil 4 UHD: import and export of characters and enemies, room
  import, and repacking edited files back into the game's archives. See
  `docs/modding-a-character.md` for the full edit-and-repack workflow.
- Import support for Devil May Cry 4 Special Edition, as its own app: it is a
  later engine generation than the 2008 game albam already reads under "dmc4"
  (mod 210 with the materials in a separate .mrl, textures 158/159, version 7
  archives). A vertex format id is now read as what it is - the hash of the input
  layout's shader object in the upper 20 bits, that layout's index in the game's
  own list in the lower 12 - so the parser keys on the layout, an index that
  drifts between games cannot land on the wrong one, and export writes the target
  game's own index. Previously such a file imported as an armature with every
  mesh quietly dropped.
- Devil May Cry 4 Special Edition's own shader data, taken from the game's
  AppShaderPackage.mfx: its $Globals is a 43-member, 384-byte layout now described as
  cb_globals_dmc4se and exposed as material properties (the earlier games' layouts are
  288-480 bytes and read only part of it), CBFresnelSchlick gains a struct and a
  property group, 15 feature flags and the tShadowMap texture slot the game uses were
  named from the same file, tThinMap became a real texture slot wired into the MT
  Framework shader group (it was one of the two textures albam recognised by hash
  but had nowhere to put), and a flag variant a property does not offer no longer
  aborts a material import.
- Export for Devil May Cry 4 Special Edition: .mod geometry and .mrl materials survive a
  trip through Blender. It writes the game's own vertex format indices, its 384-byte
  $Globals, the CBFresnelSchlick buffer and the reflect CB pair its materials read, and
  texture headers carry 158 / 0x80. Measured against the shipped files: material command
  sets match exactly on the models checked, all 31 textures come back byte-identical, and
  the exported .mrl is the same size as the original.
- The texture format codes of the 157-generation games are read from the engine's own
  `nDraw::FORMAT_TYPE` enum, taken from DMC4SE's shipped PDB. Two of DMC4SE's codes are
  not the DXT family albam assumed: 25 is BCX_GRAYSCALE (one BC4 channel, its specular
  and thin maps) and 31 is BCX_NM2 (two BC4 channels, its normal maps), so both are
  now written as ATI1/ATI2 DDS and Blender decodes them correctly. Block sizes for
  BC4/BC5 are handled in one place, which also fixes the mipmap offsets written for
  them.
- Normal map round trip for Devil May Cry 4 Special Edition. DMC4SE stores normals as BC5
  with x in red and y in green, and writes the components as (n + 1) * 255/4 - a neutral
  of 63.75 rather than the usual 128 - so the imported map was read as a colour texture
  and the shading normal came out wrong. The shader group now takes two input switches,
  "Normal X in Red" and "Normal Half Range", which pick x between the alpha and red
  channels and double x and y, so the material keeps the same plain image -> group wiring
  as every other game and the decode stays inside the group - in a nested node group of its
  own, so the shader graph gains two nodes, not a swizzle chain. Export encodes back to BC5: an
  untouched import still round-trips byte for byte, while a replaced or edited map (a
  standard tangent-space normal, a grayscale image, any DDS) is decoded per mip level and
  re-encoded, with BC4 for the game's single-channel specular/thin maps.
- Fixed DMC4SE's vertex normals: the game stores them as IEF_S8N (signed 8-bit
  normalized) where the older games use unsigned bytes, and the engine's own shader
  package says so for every input layout (Normal IEF_S8N x3, Tangent IEF_S8N x4,
  Occlusion IEF_S8N). Reading them unsigned gave a value of the wrong sign and half the
  magnitude, so imported models were shaded inside-out. Decoded as signed the normals
  line up with the mesh's own geometry at 0.93-0.97 instead of -0.33, and export encodes
  them back the same way. The bridge/NonSkinB layouts use the other form the package
  lists, IEF_SCMP3N: one packed 10:10:10:2 word holding a unit vector, but that vector is
  perpendicular to the surface, not the normal (no axis order fits, and the best possible
  rotation only reaches 0.16-0.5), so those meshes have no normal in the file and are
  shaded from their own geometry instead.
- Fixed the DMC4SE file tree: the app had no fs_root_loader registrations, so mounting the
  game folder fell back to a plain directory listing - the import panel showed the .arc
  files as ordinary files, with none of their contents, and no model could be picked
  from the tree. Both the folder and the single-archive loaders are registered now, and
  a folder without a dot in its name is no longer mistaken for an archive when mounted.
- Import of Resident Evil: Operation Raccoon City characters, skeletons and
  animations. No export yet for this game.
- Autofixer for export: automatic mesh tweaks such as mesh triangulation and set object transformations. This is more beginner friendly.
- Import option to batch import all `.mod` files from a selected folder at once
- Export option to remove orphaned textures from `.arc` files when using custom texture paths
- Error message for the case when there is no mesh to export
- Support for navigation mesh import-export (Resident Evil 5)
- Autosorter tool to automatically set `alpha priority` values for hair cards
- Experimental support for LMT export (Resident Evil 5)
- App Settings button next to App selection. Allows to set the root folder of an app. Its content is stored in apps-userdata.ini, in Albam's extension directory.
- Reading and packing `.arc` archives from Devil May Cry 4, whose entries are XMemCompress (LZX) streams rather than zlib, and which number their file types differently. These archives can now be repacked, and their contents written back. The XMemCompress encoder this needed is verified against real archive entries and against an independent LZX decoder, but has not yet been confirmed by loading an edited archive in the game
- BakeOfLight tool that simplifies baking lightmaps and vertex colors for Resident Evil 5
- Face Painter tool for quicker editing of game data stored as materials (nav, sbc)
- Vertex Groups Merger now has an option for batch merge
- Tools: VF Guesser
- Color Palette to Face Painter tool
- Warning when writing a `.mod`/`.mrl` into an `.arc` references a texture path
  that isn't among the arc's own entries or any other arc the VFS has loaded -
  catches a texture renamed past the duplicate-path check without a `.tex`
  actually landing at the new name, which the game reads as a crash or an
  endless load rather than a missing file
- Export warning when a mesh's Group ID isn't one of the ones in the model's groups table
- Export encodes a non-DDS texture (PNG, TGA, etc.) to DDS instead of refusing it, picking the compression format from the texture's slot (diffuse/normal/specular) and alpha channel and setting the compression property to match, so the two can never disagree
- Import warning listing materials' textures that weren't found in any loaded arc, with a hint to load `Core.arc` first for apps like Resident Evil Revelations 2 where shared textures live there
- Export now checks three preconditions before writing and raises a clear error instead
  of a raw crash: a mesh influenced by more than 32 bones, a mesh whose vertex count
  or vertex index would overflow the format's 16-bit fields, and a UV coordinate too
  large for the half-float format to store
- Autosetter now names a texture that never had a path set after its in-game slot
  (`_BM`, `_NM`, `_MM`, `_LM`, `_AM`, `_CM`, `_DNM`), based on which shader socket it's
  plugged into. A texture already carrying a suffix (e.g. one re-imported from a real
  game file), wired into slots with different suffixes, or whose suffixed name another
  image already uses is left unsuffixed
- "Copy report to clipboard" button on the import/export error popup, so a #support
  user can paste the full error and traceback directly, without being asked to find
  it in the system console
- Import of Ultimate Marvel vs. Capcom 3 characters, materials, textures and
  archives. No export yet for this game
- Add an option to move imported files into Blender collections
- Import and export of grid collisions (`space_div_type_triangle == GRID`, the
  .sbc files of Resident Evil Revelations' `*_f1` floors)
- Animation import and export for Devil May Cry 4 Special Edition

### Fixed

- Dragon's Dogma: importing only the main LODs skipping meshes drawn at near distance whose level of detail mask isn't 1 (3, 7, 15). 13 enemy models and 34 object and stage models imported empty, and parts such as the Eliminator's skin and the Succubus' and Siren's wings were missing
- RE6 import: IASkinTBN2wt meshes (e.g. em6510) importing untextured and unskinned, with the uv and bone indices read from each other's bytes
- Exporting a non-power-of-two texture with mipmaps for Resident Evil 5 or Devil May Cry 4
  writing mipmap offsets and data laid out differently from the game's own `.tex` files from
  mipmap 3 on, and importing one giving a DDS whose smaller mipmaps image editors read from
  the wrong place
- Exporting two images that point at the same texture path (e.g. `pl_VTF` and `pl_VTF.001`
  after importing a model twice) refusing to export and asking for a unique path, even when
  both are the same texture. Identical images are now exported once; images that really
  differ fail with a message saying what differs (size, settings or pixel data)
- Exporting a texture for Resident Evil 0, 1, 6, Revelations 1 and 2, Dragon's Dogma and
  UMvC3 writing a compression format that contradicts its DDS data (black screen, endless
  loading or glowing textures in game). The DDS header now decides the block format; the
  image's Compression Format property only picks among the codes that match it, and a
  mismatching one is replaced with a warning. A DDS format the game can't use (e.g. a DX10
  header) fails with a clear message
- Exporting a texture from a DDS saved without mipmaps (mipmap count 0, as GIMP, Paint.NET and NVTT write it) failing with `ConsistencyError: Check failed: mipmap_offsets`. A DDS with less pixel data than its header's mipmap count needs now fails with a clear message instead
- Exporting a material that uses `FShininessMap` (e.g. Resident Evil: Revelations enemies) dropping its shininess texture and the flags that go with it, which broke the material in game
- MT Framework shader preview tilting every normal per UV island when no detail map is linked, and the Autosetter leaving added normal, specular and detail images as sRGB
- Exporting a `.mod` whose mesh has its Armature modifier pointing at another armature now says so, instead of failing with `ValueError: N is not in list`
- Repacking an `.arc` overwriting every entry's flags with a fixed value, instead of carrying over the one the archive already held
- Import of meshes with Nan UVs
- Triangulation function(now it keeps custom normals)
- Missed value in .tex `value` enumerator for RE6 render targets
- Missed `FTransparencyDodgeMap` in `FTransparency` enum for RE6 maps
- Import SBC for DMC4
- Issue with SBC generation that broke high collision mesh (eff) and left holes in low collision mesh (scr)
- Typo that set wrong name ("name") for the color attribute layer
- Typo that brightened vertex colors on every import-export round trip
- Vertex colors losing precision on every import-export round trip
- Vertices export with multiple attributes, causing artifacts around UV seams
- Crash when disabling and re-enabling the addon within the same Blender session
- Installing the addon from GitHub's "Code > Download ZIP" instead of a release zip crashing with a bare `ModuleNotFoundError` and no indication of why
- Duplicate file-load handlers left behind after disabling and re-enabling the addon
- Animation blocks that never move losing their length on export, so a static
  hold played back as a single frame
- Exported animation tracks that could not be read back, when a rotation's
  quantized components summed past unit norm
- Animation tracks landing on an unrelated bone when the skeleton has no bone
  for that animation id, dropping the id from an exported `.lmt`
- A second animation file imported onto the same skeleton leaving its limb
  chains solving towards goals none of its blocks move
- Spurious "Array iterator out of range" messages printed on every export of a mesh with fewer UV layers than the vertex format allows
- Autorename Bones applying one game's name corrections to every rig renamed
  afterwards in the same Blender session, silently giving them plausible but
  wrong bone names
- Resident Evil 5 and Devil May Cry 4 models with more than 65536 vertices importing with
  stretched, spiky meshes, because their later meshes re-read the start of the vertex buffer
- Exporting a material appended from another `.blend` failing with "Some materials are not
  using the 'MT Framework shader' group", since appending renames the group's copy to
  `MT Framework shader.001`
- Two archives added under the same name sharing one file-tree state, so
  expanding either one listed both archives' contents
- "Batch import folder" importing a second, same-named archive's identically
  placed files along with the selected folder's own
- Export of a texture whose relative path doesn't fit a material file's
  64-byte path field failing with an unreadable "Check failed: filler" error
  instead of naming the images to shorten
- A model imported from the second of two same-named archives taking its
  materials and textures from the first archive's `.mrl` and `.tex` files, so
  the mesh was right but silently wore the other archive's look
- Fix hardcoded UV scale factor for detail maps
- `.lmt` export retargeting bone ids through whichever armature the import
  panel currently pointed at, instead of the one the animation was imported
  onto, silently renumbering or dropping tracks when a second character had
  been imported since. Export now also refuses a block whose action keys only
  bones the rig has no "Anim Retarget" id for, instead of writing it out with
  no tracks
- An animation block created rather than imported exporting as an empty slot,
  so a new animation could not be added to an `.lmt`. Whether a slot holds a
  block is now derived from the block having tracks, so the block's "Offset"
  field is gone: it no longer has to be hand-edited to a non-zero number to
  add an animation, and setting it to 0 can no longer delete the block from
  the exported file
- A wrong app_id or a duplicated relative path on an exported image, and
  importing a `.sbc` file with the wrong App selected or a truncated `.sbc`
  file, now show a clear error instead of an `AttributeError` or a raw Kaitai
  parsing error. Images with no relative path set are no longer reported as
  duplicates of each other
- Reopening a `.blend` with an archive or folder already added to the VFS
  raising a `KeyError` on import, instead of remounting the root
- Files exported earlier in a session going stale after saving and reopening
  the `.blend`
- Exporting a model with no armature crashing, instead of just skipping its
  (nonexistent) bones data
- Importing a `.lmt` raising `AttributeError` on Blender 4.4 and later, since
  Blender moved actions' fcurves and groups behind layers and slots
- The extension zip only bundling dependency wheels for the machine that
  built it, so the add-on failed to enable on other platforms
- Importing any model on Blender 5.x printing a deprecation warning once per
  material
- A bone's exported weight bound skipping a vertex whose weight looked
  negligible but rounded up to a real nonzero value on export, leaving that
  bone's bounding box too small in the exported file
- Export always forcing a mesh's `disp` flag to true for RE0, RE1, RE6,
  Revelations, Revelations 2 and Dragon's Dogma, overwriting whatever the
  mesh actually had set
- Autorename Bones not carrying a bone's Mirror Bone link through the rename
- Autosetter compression format value for Diffuse maps with alpha transparency
- Export failing with a file-not-found error on images that have no file on disk, such as
  ones generated in Blender

### Changed

- A bone's animation re-targeting id is now an Albam custom property on the pose
  bone, shown as "Anim Retarget" in the Bone tab, instead of the raw
  `mtfw.anim_retarget` property. Rigs in `.blend` files saved with the old
  property are migrated the first time they are used
- Contex-related tools such as Handshaker, Face Attribute Editor. VertexGroupsMerger moved to Blender tools tab
- "Export edited bones" is now on by default, so the skeleton (bone positions, parents,
  animation ids and mirrors) is written from the armature and rig edits reach the game.
  Turning it off copies the source file's skeleton as before. Rigs from `.blend` files
  saved with 0.5.0 keep the source file's mirror bones
- Bone renamer now creates bone collections
- Custom texture path field in now hidden, Autosetter uses .mod file directory
### Removed

- Split UV Seams tool, no longer needed now that export splits vertices automatically

## [0.5.0] - 2026-04-03

### Added

- Support for importing files from unpacked files, using folders
- Devil May Cry 4 import/export support (from uncompressed files only)
- Error message when exporting images with the same relative path
- Group ID to names of baked hand (hand shaker tool)
- Blender UI message when importing/exporting is finished
- Texture import support
- Blender 5 support
- Tools: Batch Transfer Weights operator
- Tools: Set Armature Object
- Tools: Use Clones toggle for Separate by Material operator
- Tools: messages when operators finish jobs

### Fixed

- Collision format (sbc) version 156 (RE5) import
- Render Targets format (rtex) export
- Issue with batch props pasting
- Tools: minor fixes
- RE6 import: em5600

### Changed

- Layout of import/export seetings in UI
- Layout of tools and minor renames

### Removed

- Blender 3.6 support
