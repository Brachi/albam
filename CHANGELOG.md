# Changelog

All notable changes to this project will be documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)

## [unreleased]

### Added

- RE4 UHD character workflow (see `docs/re4uhd-character-packages.md`):
  - Import whole character: every model part of a character on one skeleton,
    grouped into Head & hair, Body, Hands (alternate poses hidden) and
    Accessories, plus a Simple view of one editable object per group that
    export splits back into the game's parts
  - Character catalog: which archive is which character and game mode, its
    packs, cutscene parts and per-part `.tpl` overrides (hands import with the
    glove, not the radio). Leon and Ada's Separate Ways, Assignment Ada and
    Mercenaries models verified in game. Weapons: which Em/wepNN.udas is each
    gun of Leon, Ada, HUNK and Krauser, seen in game (imports titled
    "wep02 - Leon S. Kennedy (handgun)"; a weapon's mod is named
    "Leon handgun", not after the character's body mod)
  - Weapons in the attache case: the case and the merchant draw each gun
    with a small copy of its in-hand texture (pack 3b0000LL, one per
    language). Export Character ARC of a repainted gun writes that copy too,
    for Leon's handgun, Blacktail, Punisher, Red9, Broken Butterfly,
    shotgun, TMP, semi-auto rifle and mine thrower (catalog `case_textures`).
    The case models are SS/<language>/ss_pzzl.dat (entry 2 x item); a gun
    whose body was reshaped gets its case model rebuilt from it, turned and
    scaled into the case and shrunk into its cell when it got bigger
    (catalog `case_model`, new package target kind `dat`). The gun
    examined from the case (SS/item/idmNNN.bin, pack 43000NNN) is rebuilt
    from the gun in hand when its body or its textures changed (catalog
    `examine_model`).
    Also the Striker, rifle, Chicago Typewriter, riot gun, Killer7
    (Em/wep06.udas; wep44 is Wesker's) and handcannon (Em/wep15.udas); the rifle's
    body is Em/wep09.udas, wep16 holding only its scope. The riot gun's case
    texture is no copy of its in-hand one and only it draws it, so it is
    redrawn: the in-hand texture goes there with the case model, whenever
    the body or that texture changed (catalog `redrawn`).
    Ada's Blacktail (wep54, wep04 being Leon's), Punisher (wep38), TMP (wep39),
    semi-auto rifle (wep40) and shotgun (wep48) rebuild their models in the case of Separate Ways and Assignment
    Ada, SS/<language>/omk_pzzl.dat with pack 2e0000LL (catalog `case_model`
    `archive`), leaving Leon's ss_pzzl.dat alone; her shotgun is examined
    from SS/item/idm047, her own, and her Blacktail from idm027 - Leon's
    Blacktail's too, rebuilt all the same at her request. The others are
    examined from Leon's guns' files and are left as they are.
    A gun replaced with one drawing a texture the mod adds to the weapon's
    pack gets a copy of it in the case's pack (the case .tpl one slot longer),
    and the inventory screen's copy of the gun the character holds
    (SS/cmn/ss_wepNN.dat, pack 2000NNNN) is rebuilt from the changed parts,
    with copies of their new textures (no larger than the screen's own).
    Ada's case file (omk_pzzl.dat) is kept within 1,440,000 bytes like
    Leon's - the merchant crashed with it at 1,871,168 - and a gun too heavy
    for the case file is simplified for the case (Blender's Decimate,
    UVs and normals carried through) instead of left out.
    Exporting a gun with a 2048 texture took over 6 minutes: shrinking a
    texture now averages blocks of pixels (Blender's numpy spent 19 s per
    resample the general way), a case model is built once for every
    language, and a release build compresses its .lfs files in parallel
    child processes (the same bytes) - about 40 s now
  - The attache case file (ss_pzzl.dat) is kept within what played in game:
    the game loads it into memory it set aside, and at 1,450,336 bytes (four
    guns rebuilt) the merchant crashed while 1,440,000 played. Over that, the
    Fluffy build leaves the rebuilt case models that grew most as the game
    has them (a redrawn case texture goes back with its model) and says so
  - Replace with selection (weights transferred and fitted, materials
    converted), Attach mesh to part, Hide part in game, Fit weights to RE4
    limits
  - Autoset texture params for RE4: converts materials, marks new textures,
    fills mesh header values, gives normal-mapped materials shine, fits
    weights, warns about foreign and missing weights
  - Export Character ARC: an R4CA package (`.arc`) holding only what changed,
    bound to the files it was made against, plus a ready-to-install Fluffy
    Mod Manager mod; packages can be combined. Reads originals from Fluffy's
    backup while mods are installed; fast uncompressed test builds
  - Leon's cutscene parts: one edit applied to all 139 cutscenes and their
    scene packs
  - Ashley (normal and Pop Star): Import whole character brings her cutscene
    model; Export Character ARC applies the edit to her 27 cutscenes of that
    outfit and to her gameplay model, weights renumbered through a bone map
    between the two skeletons (not re-transferred)
  - New textures on cutscene parts, appended to every scene pack
  - An edit of Pop Star Ashley also goes to her second gameplay copy (pl15);
    the normal outfit also goes to her castle copy (pl11) and to pl21 (whose
    own face is kept); importing pl21 opens the normal cutscene model
  - Ashley's face written alike to both of her head .tpl files, her hands
    drawn with the body .tpl, and the hand pose only pl15 has filled from the
    edited pl05 hand (found with a user's mod in game)
  - Ada's cutscene models: the red dress (11 cutscenes, gameplay pl02) and
    the spy outfit (13 cutscenes, gameplay pl0c), as for Ashley; a cutscene
    may name a part otherwise (catalog `aliases`)
  - Cutscene fingers no gameplay part weights stay out of the gameplay body
    (they made a second, open hand on Assignment Ada)
  - Export Character ARC of Mercenaries / Assignment Ada (pl0b/pl0c) puts her
    glove where the weapons made only for Separate Ways Ada (her shotgun)
    look for their hands' texture - body .tpl slot 0, until now the belt
  - The slot-overflow refusal says how to get out of it (export every part
    again)
  - Parts over 65535 corners spill into the other parts of their group
  - Crash checks before a mod is written (no bones, changed skeleton, texture
    slots or entries that do not exist) and a warning, with the measured
    limit, when a character model is too heavy for the unpatched game
- Support for Resident Evil 4 UHD: import and export of characters and enemies, room
  import, and repacking edited files back into the game's archives. See
  `docs/modding-a-character.md` for the full edit-and-repack workflow.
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

### Fixed

- RE4 UHD Export Character ARC with "Export only visible meshes": the alternate
  hand poses, hidden in the viewport by design, were written as invisible parts
  when the character was not in the Simple view (Leon's hands vanished in game)
- RE4 UHD Export Character ARC: a body replaced whole and over the 65535-corner
  limit of one part failed ("other parts of its group (none)"): the parts
  "Replace whole group" hides are one triangle on one bone, which read as a
  rigid attachment and were left out of the spill. A model of several meshes
  now gives geometry away from each of them, not only the largest, and each
  filled part keeps a little room for the estimate's error
- RE4 UHD Export Character ARC: a part with more than 255 bone-weight
  combinations (the format's limit) only warned, and the model broke into
  hundreds of pieces in game; its weights are now fitted on export
- RE4 UHD: a part over the 65535-corner limit no longer spills into parts the
  game draws rigidly (one weight combination in the game's file: Leon's
  pl08_006/012, the knife) - spilled there, Leon's RE8 body came out shattered.
  With nowhere else to go, the export stops and says how far to reduce
- RE4 UHD Export Character ARC to Fluffy: new textures in Leon's campaign
  texture packs are reduced, largest first, to fit what his inventory holds
  (HD 7 MB, SD 1.35 MB) - with an 11.2 MB pack, opening the inventory crashed
- RE4 UHD Export Character ARC: flat shaded meshes are named, with the face
  corners they would write after Shade Smooth (Leon's RE8 body: 170638 flat,
  about 94500 smooth), in the report and in the over-the-limit error
- RE4 UHD Export Character ARC honours "Don't group meshes by vertex format"
  (also shown in its dialog): a part past the corner limit hands whole
  accessory meshes (half their weight or more on one bone) to the free parts
  of its group the game draws rigidly, held by that bone. Leon's RE8 body fit
  with no Decimate - grenades, magazines and radio in pl08_006 - and played
  fine in game
- RE4 UHD Export of a single part (a model imported part by part) also fits
  weights past 255 combinations and names flat shaded meshes
- RE4 UHD Replace with selection of a part with another model's imported part
  (Separate Ways Ada's hands on Mercenaries Ada): the new mesh kept that
  model's record, so the export refused the part's changed bone table; the
  replaced part's own record now wins; textures the new part reads from the
  other model's pack (01000016) are copied into the model's own pack, which
  is the only one the game opens for it
- RE4 UHD Mercenaries / Assignment Ada: the hands of the weapons made for
  Separate Ways Ada (shotgun) copy the hands the mod writes - bare hands give
  bare weapon hands, a new glove the new glove - instead of always the game's
  glove; the other weapons (handgun, rifle), whose hands draw the glove slot
  of the body .tpl, get the mod's hands too when its hand poses no longer
  draw the glove
- RE4 UHD Export Character ARC of a model imported while a Fluffy mod is
  installed (to make a new mod on top of it): the mod's parts left alone in
  Blender were left out as unedited, and its textures (slots the mod added,
  or game slots it pointed at its own images) were named but never written,
  so the package only worked with that mod installed - or gave back the
  game's parts. Those parts and textures are now written into the package
- RE4 UHD weapon models (Em/wepNN.udas): Export Character ARC failed on
  every weapon - their own texture pack is 020000NN, not 010000NN - and the
  package check refused the hands inside Ada's weapons, which the game draws
  with the character's body .tpl (slot 6 of wep38, whose own .tpl has 2). All
  48 weapon files with a model now import, export and package
- RE4 UHD simple view: Alt+H (Show Hidden) after Import whole character
  brought every game part back on top of the Head / Body / Hands objects -
  two bodies in the viewport. The parts' collections (pl0b Body...) are now
  hidden as a whole; showing one is how to work part by part
- RE4 UHD simple view: writing an edited group object (Head / Body / Hands)
  back into its parts cleared the weights of the new mesh, so the edited parts
  exported on bone 0 and stood in the T-pose in game; the same pattern also
  wiped the weights of pieces spilled into a hidden part and of a part hidden
  for "Export only visible meshes"
- RE4 UHD cutscene to gameplay: the hands of a cutscene body (Ashley's) were
  kept in the gameplay body, on top of the animated hand parts; the hand bones
  are now told from the skeleton, and only the game's own hands leave (a
  modder's geometry on the hand bones, such as a jacket's cuffs, stays)
- RE4 UHD grouping: hand poses are told from the skeleton - Ashley's left hand
  poses were filed under the head, Ada's hand poses (pl0b/pl0c/pl02) under the
  accessories
- RE4 UHD cutscene export: the scene `.tpl` of a whole-character export was
  dropped from the package (named without its folder), so new textures on a
  cutscene part (Ashley wearing Leon's jacket) drew garbage in every scene;
  textures taken from another character's pack are now copied into each
  scene's own pack
- RE4 UHD export speed: every game `.lfs` read was decompressed again on each
  export, by Blender and then by the Fluffy builder (over 20 minutes for
  Ashley's cutscene model); payloads are now kept on disk between exports
  (refreshed when a file changes) and decompressed in parallel the first
  time: about 3 minutes the first time, 20 s after, plus 15 s for the mod
- RE4 UHD export: a scene `.tpl` was read from what Blender had mounted, so a
  mod uninstalled after opening the scene was taken for the original
- RE4 UHD export: a part's header and bone table were read from its first mesh in
  name order, so a new mesh named ahead of the imported one wrote the part with no
  bones, and a mesh copied from another part changed its skeleton (both crashed the
  game); new normal maps were ignored (material flag left off) and lost their Y
  channel (DXT1); parts sharing a `.tpl` exported one at a time overwrote each
  other's new textures; game `.lfs` files stayed open after an export, so Fluffy Mod
  Manager could not install while Blender was running
- RE4 UHD texture export (#395): an unmatched pack replacement is refused, the
  companions of a replaced file are backed up, shared images remember every `.tpl`
  slot they are in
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
