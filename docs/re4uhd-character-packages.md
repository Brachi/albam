# RE4UHD: whole characters, character packages and Fluffy Mod Manager mods

A faster route than repacking archives by hand (see `modding-a-character.md`):
import a character whole, edit it like a normal model, and export one package
that records only what changed, plus a mod folder ready for
[Fluffy Mod Manager](https://www.fluffyquack.com/). Everything here has been
done end to end in the running game (Steam UHD release) unless it says
otherwise.

## The workflow

1. Set the app to **RE4UHD**, **Add Files** a character archive from the
   install, e.g. `BIO4/Em/pl16.udas.lfs` (Ada, Separate Ways) or
   `BIO4/Em/pl00.udas.lfs` (Leon, jacket).
2. With it selected, **Import whole character** (right under Import, and in the
   **RE4 UHD Character** panel).
3. Edit: replace the body or head with your own model, attach meshes, repaint
   or add textures.
4. **Autoset texture params**.
5. **Export Character ARC**: save the `.arc` into Fluffy's `Games/RE4/Mods`
   folder and keep **Fluffy Mod Manager mod** ticked.
6. Refresh Fluffy's mod list and install. Blender can stay open.

## Import

- **Import whole character** imports every model part of the archive on one
  shared skeleton, the part with the most bones first, grouped by what each
  part's bone table and weights say it is: *Head & hair*, *Body*, *Hands*
  (alternate hand poses in their own hidden collection, since the game swaps
  between them) and *Accessories*. A part whose table names the whole
  skeleton but whose vertices sit on a single bone is an attached object, not
  a body piece: Ada's `pl16_010` and Leon's `pl00_009` are the knife, on
  bone 10, drawn only while it is used.
- **Simple view**: the import also builds one editable object per group -
  *Head (head + face)*, *Hair*, *Body*, *Hands* - the way a Revelations 2
  character is a few files. Each face remembers its part (`cie_part` face
  attribute); export splits the objects back into the game's parts. The split
  is lossless, an unchanged part is not rewritten (its shape keys stay), and a
  part left with no faces is hidden in game. Hiding a group object and editing
  its parts directly is taken as part-by-part work: that group is not synced.
- **Character catalog** (`albam/engines/cie/data/re4uhd_characters.json`):
  which archive is which character and game mode, which packs hold its
  textures, its cutscene parts, and per-part `.tpl` overrides where the
  "nearest .tpl" rule picks the wrong one (the hands of Leon and Ada import
  with the glove, not the radio). Verified in game: Leon `pl00` (gameplay and
  cutscenes), Ada `pl16` (Separate Ways), `pl0c` (Assignment Ada), `pl0b`
  (The Mercenaries), each including its inventory screen. The other entries
  come from community documentation of the 2007 port.
- **Ashley, cutscene first**: her cutscene model is better than the gameplay
  one (6801 vertices on the body against 5265, a face with facial animation)
  and is her own six parts (`event/model/ev0100/ev0100`-`ev0105`): the
  `r*.evd` cutscenes hold the normal outfit, the `s*.evd` ones Pop Star.
  Import whole character on `pl01`, `pl05` or `pl15` imports that model (from
  `r117s00` / `s117s00`). Export Character ARC applies the edit to the 27
  cutscenes of the outfit and, with *Also apply to gameplay*, to the gameplay
  model: each edited cutscene part is copied into the gameplay part the
  catalog pairs it with (`gameplay.parts`), its weights renumbered through a
  bone map (`crossrig.py`: same id, or nearest bone, else the parent) and its
  vertices moved by the rest-pose difference (the fingers, Pop Star's skirt).
  Faces held by bones the gameplay part never uses are left out - the
  gameplay body has no fingers, the hands are parts of their own. Pop Star
  ships twice (`pl05` and `pl15`, the same meshes with packs of their own);
  every edit goes to both (`twins` in the catalog). The normal outfit also
  goes to `pl11` (the castle's copy) and to `pl21`, which has meshes of its
  own: there the edited parts take `pl11`'s positions and `pl21`'s face and
  head piece stay its own (`layout_twins`) - `pl01`'s face grimaces with
  `pl21`'s facial animations.
- **Ada, cutscene first**: her cutscene model is her own parts on a 225-bone
  skeleton (`em/pl02/pl020a`, `pl020e`, `event/model/ev0200/ev0201`-`ev0203`,
  `pl020g`). The `r*.evd` scenes show the red dress (gameplay `pl02`); the
  `s*.evd` ones, and two island scenes where the body is called
  `event/model/ev0c00/pl0c0a.bin` (`aliases` in the catalog), the spy outfit
  (gameplay `pl0c`, Assignment Ada). Import whole character on `pl02` or
  `pl0c` opens that model; Export Character ARC writes both. Separate Ways
  (`pl16`) and The Mercenaries (`pl0b`) have no cutscene model.
- **Ada's weapons**: the game swaps each weapon for Ada's version when she is
  the player. Most draw her hands with the character's glove (body `.tpl`
  slot 6); the ones made only for Separate Ways Ada (her shotgun,
  `wep13/19/42/45/46`) carry no `.tpl` and draw body `.tpl` slot 0 with
  `pl16`'s hand UVs - the belt on `pl0b`/`pl0c`. Export Character ARC of those
  two (`sw_weapon_hands` in the catalog, `weapon_hands.py`) appends her glove,
  transferred onto `pl16`'s hand UVs, puts it in slot 0 and moves the belt to
  a new last slot; the weapon archives are left alone.
- **Weapons in the catalog** (`weapon.*` targets, seen in game by painting
  each weapon's pack with its number): Leon handgun `wep02`, Blacktail
  `wep04`, Punisher `wep01`, Red9 `wep03`, Broken Butterfly `wep05`, TMP
  `wep11`, shotgun `wep07`, riot gun `wep33`, Striker `wep08`, rifle `wep16`,
  semi-auto rifle `wep10`, mine thrower `wep14`, Chicago Typewriter `wep12`;
  Ada Punisher `wep38`, TMP `wep39`, semi-auto rifle `wep40`, shotgun
  `wep48`, bowgun `wep50`; HUNK TMP `wep29`; Krauser bow `wep28`. Wesker's
  pistol is not placed yet. Leon's rocket launcher is no `wep` file: it is a
  part of his body archive (entry 114 of `pl00/06/08/09/10/19`), drawn with
  texture 22 of `01000000` (12, 23, 25, 22, 24 in the other outfits); its
  rocket is another part, not placed yet.
- **Weapons in the attache case**: the case and the merchant's screens draw
  each gun with a small, square copy of its in-hand texture, kept in pack
  `3b0000LL` (one copy per language; `3b000000`, Japanese, in an order of
  its own). The gun examined from the case is another model
  (`SS/item/idmNNN.bin`, pack `43000NNN`, UVs of its own) and is not
  updated yet. The catalog's `case_textures` says which texture of the
  weapon's pack each case copy is made from; Export Character ARC of a gun
  whose texture was repainted scales it to each copy's size and writes it
  there too (`case_textures.py`). Seen in game (case texture of `3b000001`):
  handgun 90, Blacktail 94, Punisher 84, Red9 93, Broken Butterfly 99,
  shotgun 105, TMP 117, semi-auto rifle 114, mine thrower 127. Not done:
  the riot gun (175) and rifle (111) case textures are no copy of their
  in-hand texture; Leon's rocket launcher (124 from `01000000` #22, its
  rocket 123 from #20). The first export of a gun decompresses the eight
  case packs, which takes a minute or two; later ones use the cache.
- **Models in the attache case**: the case and the merchant draw every item
  with a model of its own, entry `2 * item` of `SS/<language>/ss_pzzl.dat`
  (a DAT of 408 entries; the entry after it is the item's .tpl into pack
  `3b0000LL`; `item` is the number the examine model is named by, `idm023`
  and entry 70 for the handgun). Neither `Em/wepNN.udas` nor
  `SS/cmn/ss_wepNN.dat` (another screen's, pack `20000002`) changes the case:
  tested in game by stretching each. A gun's case model is its in-hand body
  part turned and scaled (16/15 for the handgun; the shotgun's barrel
  shortened to 0.76), fitted on corners with shared UVs by
  `research/tools/gen_case_models.py` into the catalog's `case_model`
  (`entry`, in-hand `part` and `tpl`, 3x4 `matrix`). Export Character ARC of
  a gun whose body part changed writes that part, mapped into the case, over
  the case entry of every language (`case_models.py`, package target
  `dat:SS/eng/ss_pzzl.dat#070`); its materials draw with the case copies of
  their textures, and the shadow quad the case lays under every item is
  kept. That quad is the item's cell (300 x 200 for the handgun): a gun that
  grew past it is shrunk evenly and slid back into it.
- **The gun examined from the case**: `SS/item/idmNNN.bin` (NNN = the item
  in hex, `idm023` for the handgun) with `idmNNN.tpl` into pack `43000NNN`.
  A finer mesh than the in-hand one (4076 corners against 518 for the
  handgun, a 512 x 1024 texture against 256 x 512) with UVs of its own,
  placed where the in-hand body part lands turned and scaled (fitted on
  closest points by `research/tools/gen_examine_models.py` into the
  catalog's `examine_model`). Its UVs fit no texture a mod paints, so
  Export Character ARC of a gun whose body part or any texture that part
  draws changed rebuilds it from the gun in hand: the part through the
  matrix, a .tpl of the part's slots pointed at the examine pack, and the
  in-hand textures over that pack's first entries (`examine_models.py`).
  The examine view then shows the in-hand detail, not the finer original.
  Guns covered: handgun, Punisher, Red9, Blacktail, Broken Butterfly,
  shotgun, Striker, rifle (its body is `Em/wep09.udas`; `wep16` is only
  the scope), semi-auto rifle, TMP, Chicago Typewriter, mine thrower and
  riot gun, Killer7 (Em/wep06.udas) and handcannon (Em/wep15.udas) in the
  case and the examine view. The riot gun's and the Killer7's case textures
  are redrawn as described next. The riot gun's case texture
  (175, 142 in Japanese) is no copy of an in-hand one and no other item
  draws it: its `case_textures` entry is `redrawn`, so the in-hand texture
  is written there with the case model (drawn with the in-hand UVs) whenever
  the body or that texture changed. Each language's ss_pzzl.dat is kept
  within 1,440,000 bytes, what played in game (the merchant crashed at
  1,450,336): over that, the Fluffy build leaves the rebuilt case models
  that grew most as the game has them, with their redrawn textures, and
  says which. Ada's Blacktail (`wep54`; `wep04` is Leon's), Punisher (`wep38`), TMP (`wep39`), semi-auto rifle
  (`wep40`) and shotgun (`wep48`) rebuild their models in her case, the one
  of Separate Ways and Assignment Ada: `SS/<language>/omk_pzzl.dat`, the
  same meshes as Leon's file with textures of pack `2e0000LL` (`archive:
  "omk_pzzl"` on the `case_model`). Only her shotgun's examine model
  (`idm047`) is hers alone. Her Blacktail rebuilds `idm027`, which Leon's
  Blacktail is examined from too; the others are examined from the same files as
  Leon's guns and are left as they are. A replaced gun drawing a texture the
  mod adds gets a copy of it in the case's pack. The inventory screen draws
  the character holding the gun from `SS/cmn/ss_wepNN.dat` (copies of the
  weapon's body and hand parts, textures in pack `2000NNNN`): the parts the
  mod changed are written there too, with their new textures. Both case
  files must stay within 1,440,000 bytes (the merchant crashes past that):
  a gun too heavy for them is simplified for the case only - in hand, on
  the inventory screen and when examined it keeps every corner. The rocket launcher is part
  of Leon's body archives, not a weapon archive, and is not covered yet.
  `research/tools/gen_case_textures.py` finds a gun's case texture copies
  by pixels. The file holds every item, so two Fluffy mods that each bring it
  do not combine: the one installed last wins.

## Edit

- **Replace with selection** (on a group object or a part): your selected
  meshes take the part's place. Weights are transferred from the original
  surface (nearest point, barycentric blend) and fitted to the game's limits,
  Principled materials are converted to the RE4 shader (base colour, normal
  map, alpha), and the part's own record (bone table, header values) is kept.
  *Replace whole group* hides the rest of the group.
- **Attach mesh to part**: a new mesh follows the part's skeleton, weighted to
  its main bone, with its material.
- **Hide part in game**: the part becomes one zero-area triangle; the entry
  stays where the game expects it.
- **Fit weights to RE4 limits**: at most 3 bones per vertex and 255 distinct
  weight combinations per part, at the finest quantisation step that fits.
- **Autoset texture params** (RE4 branch): converts materials, marks new images
  as RE4 textures with the slot values of the texture they replace, fills
  missing mesh header values, gives normal-mapped materials without shine the
  specular setting the character's own normal-mapped materials use (in RE4 a
  normal map shows almost only through specular highlights), fits every
  touched part's weights, and reports weights on bones the game does not have
  and vertices with none.
- **Normal maps**: a texture added to a material's normal slot turns the
  material's normal-map flag on (a slot whose flag is off is ignored in game)
  and is encoded keeping its alpha (DXT5, or 32-bit TGA like Leon's), where RE4
  stores the normal's Y.

## Export

- A part's header, bone table and slot count come from **its own imported
  mesh**, whatever the other meshes in it are called and whatever record a
  copied mesh carries. Taking them from the first mesh in name order wrote
  Ada's body with no bones (a mesh called "AHolster" sorted first), and a mesh
  copied from another part re-parented Ada's knife bone; both crashed the game.
- **"Export only visible meshes"** leaves out hidden meshes inside a part, and
  a hidden group object as nothing.
- **65535 corners per part.** The count export reports is computed the way the
  exporter builds strips (`assembly.estimate_corners`). Export Character ARC
  moves the overflow of a part into the other parts of its group (hidden ones
  first), whole islands at a time; a single connected mesh is cut into patches
  that fit.
- **New textures** are appended to the character's pack (HD and SD copies) in
  the format of the texture they replace; a `.dds` you supply goes in as is.
  Parts that share a `.tpl` and are exported one at a time carry each other's
  added slots within the Blender session.

## Export Character ARC

- Writes an **R4CA package** (`.arc`, see `albam/engines/cie/chararc.py` and
  `structs/r4ca.ksy`): a manifest plus content-addressed blobs bound to targets
  (`udas:Em/pl16.udas#000`, `pack:ImagePackHD/01000016.pack.yz2#033`,
  `evd:...`). Only what differs from the install is stored. Each binding
  records the hash of the file it was made against, so a package refuses to
  apply to another game version. Several packages can be baked together; their
  added textures are renumbered and their `.tpl` files rewritten to match.
- Writes a **Fluffy Mod Manager mod** next to the package
  (`<folder of the .arc>/<mod name>/modinfo.ini` + `BIO4/...` under the install's
  exact file names). It is built in a staging folder and moved in complete, so
  Fluffy never sees a half-written mod; a re-export clears what an earlier one
  wrote. Unticked **Compress for release**, files are stored uncompressed: the
  pure-Python LZX encoder was most of the export time.
- **Fluffy-aware**: while Fluffy has mods installed, the export reads the
  original files from Fluffy's `Backup` folder (found from the Mods folder the
  package is saved into), so a mod is never built on top of the previous build
  of itself. Game files are read and closed at once, so Blender can stay open
  while Fluffy installs.
- Part-by-part exports: the package gathers every export of the archive in the
  export list, the latest of each file.
- **Cutscenes**: Leon's cutscene face, head, hair and hands are the same bytes in
  all 139 event archives; a package made from one is applied to all of them and
  to every scene pack holding the same texture. Large cutscene mods are built in
  a background process (`chararc_cli.py`), with a progress log.
- **New textures on cutscene parts**: each scene draws the parts from its own
  pack, so an edited `.tpl` is rewritten per scene - slots the edit left alone
  keep that scene's texture (per-scene variants such as `ev0101_r215.tpl`
  included), a new image is appended once to each scene pack (HD and SD, same
  index) and the scene's `.tpl` points at it.

## Crash checks

Baking a package refuses, with the reason, a result the game would crash on:

- a skinned part exported with no bones;
- a part whose bone table lost an `(id, parent)` entry the game's had;
- a material slot past the largest `.tpl` of the archive;
- a `.tpl` naming a texture its pack does not have.

## Limits measured in game

| | |
|---|---|
| Corners per `.bin` | 65535 (u16 count in the header) |
| Character model archive, unpatched game | ~1.85 MB decompressed (Ada `pl16`: 1.85 MB played fine, knife and checkpoint restart included; 2.39 MB loaded but crashed on those; 2.58 MB and up crashed on load). The heaviest the game ships is 1.90 MB. Export warns past it and says how much of the edited geometry to keep. |
| With a memory patch | the 4GB patch plus a community memory DLL ran a high-poly Ada body |
| Weights | 3 bones per vertex, 255 combinations per part |

Freeing room without a patch: the loose head part (`008` in Leon's and Ada's
models, rigid on the root bone, ~0.3 MB) can be hidden; what it is used for in
game (probably the decapitation death) is not confirmed.

## Not done yet

2D menu images, an installer that bakes
several packages into the install, and in-game confirmation of the catalog's
other characters.
