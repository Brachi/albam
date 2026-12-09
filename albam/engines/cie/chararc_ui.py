"""Blender operator: Export Character ARC (RE4 UHD).

Two ways in:
- a character imported whole (assembly.import_character): every part is
  exported in one go and only the parts edited since import are packaged,
  plus whatever textures changed;
- otherwise, what Pack item takes: the archive selected in the import VFS
  and the export root selected in the export VFS.
Writes an R4CA package (chararc.py) and, optionally, a ready-to-install
Fluffy Mod Manager mod folder baked from it.
"""
import os
import re

import bpy

from ...registry import blender_registry
from ...blender_ui.error_handling import handle_operator_exception
from . import chararc
from .case_models import add_case_models, fit_case_budget
from .case_textures import apply_case_textures
from .examine_models import add_examine_models
from .menu_models import add_menu_models
from .weapon_hands import apply_sw_weapon_hands

APP_ID = "re4uhd"


def _selected_archive(context):
    vfs = context.scene.albam.vfs
    if not vfs.file_list or vfs.file_list_selected_index >= len(vfs.file_list):
        return None
    item = vfs.file_list[vfs.file_list_selected_index]
    if not item.is_archive:
        item = vfs.file_list[item.tree_node_ancestors[0].node_id]
    return item


def _selected_export_files(context):
    exported = context.scene.albam.exported
    if not exported.file_list or exported.file_list_selected_index >= len(exported.file_list):
        return []
    root = exported.file_list[exported.file_list_selected_index]
    files = []
    for item in exported.file_list:
        if item.is_expandable:
            continue
        try:
            parent = item.tree_node_ancestors[0].node_id
        except IndexError:
            continue
        if parent == root.name:
            files.append(item)
    return files


def export_files_for_archive(context, archive):
    """Every exported file belonging to `archive`, across all the exports in
    the export list, the latest export of each file winning.

    Each Export adds its own entry to the list, and only the selected one
    used to be packaged: Ada's body split over pl16_000 and pl16_010 was
    exported part by part, and the package got one part and the original
    .tpl - the grown .tpl with the new textures' slots was in the other
    entry. Files belong to the archive by name: its entries
    ("pl16_000.bin", "pl16_001.tpl") and its character's texture packs'
    ("01000016_033.dds"). Returns [vfile] in export order."""
    import re
    stem = archive.display_name.split(".")[0].lower()
    _bio4, rel = chararc.bio4_relative(archive.absolute_path or "")
    _char, target = chararc.catalog_lookup(rel or "")
    packs = {os.path.basename(p).split(".")[0].lower() for p in (target or {}).get("packs", [])}
    exported = context.scene.albam.exported
    roots = {item.name for item in exported.file_list if item.is_root}
    latest = {}
    for item in exported.file_list:
        if item.is_expandable or item.is_root:
            continue
        try:
            parent = item.tree_node_ancestors[0].node_id
        except IndexError:
            continue
        if parent not in roots:
            continue
        name = (item.relative_path or item.display_name).replace("\\", "/").rsplit("/", 1)[-1].lower()
        prefix = name.split("_", 1)[0]
        ours = prefix == stem or (prefix in packs if packs else bool(re.fullmatch(r"[0-9a-f]{8}", prefix)))
        if ours:
            latest[name] = item          # list order is export order: later replaces earlier
    return list(latest.values())


def drop_unused_new_textures(exported, game):
    """Leave out textures added to a pack (numbered past the game's last
    one) that no exported .tpl names: left in the export list by an earlier
    attempt, they would ride along unused - or, numbered with a gap, make
    the package impossible to apply."""
    from .tpl_io import read_tpl
    named = set()
    for name, data in exported:
        if name.lower().endswith(".tpl"):
            named.update((slot.pack_id, slot.texture_id) for slot in read_tpl(data)[1])
    counts = {}
    kept = []
    for name, data in exported:
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        head, _, rest = base.partition("_")
        digits = rest.split(".", 1)[0]
        if len(head) == 8 and digits.isdigit():
            try:
                pack_id = int(head, 16)
            except ValueError:
                kept.append((name, data))
                continue
            if pack_id not in counts:
                sizes = [len(chararc.pack_info(game.payload(r))[1]) for r in game.pack_files(pack_id)]
                counts[pack_id] = min(sizes) if sizes else None
            n = counts[pack_id]
            if n is not None and int(digits) >= n and (pack_id, int(digits)) not in named:
                continue
        kept.append((name, data))
    return kept


def gameplay_exports(context, cut_assembly, cut_target, game, cut_textures=()):
    """The gameplay model's exports made from an edit of a cutscene model:
    (gameplay rel, [(entry name, bytes)], [warnings]). `cut_textures` are the
    cutscene export's pack textures ("<pack>_NNN.dds"): images the gameplay
    .tpl names on a scene pack are copied into the character's own pack
    (chararc.localize_textures), these winning over the game's.

    Only cutscene parts edited since import are converted (crossrig): each
    goes, as rigged copies, into the gameplay part the catalog pairs it with
    (`gameplay.parts`), parts sharing a destination together. The gameplay
    model is imported for this - its parts carry the header, bone table and
    materials the export writes - and removed again afterwards; it stays in
    the import list."""
    from . import crossrig
    from .assembly import (asset_meshes, assembly_assets, import_character, is_mesh_bin, is_unedited,
                           spill_oversized_parts)
    from .replace import replace_part
    from .textures import reset_export_session
    pairing = cut_target["gameplay"]
    model = pairing["model"]
    edited = {}
    for asset in assembly_assets(cut_assembly):
        name = asset.albam_asset.relative_path.replace("\\", "/").lstrip("/")
        if name in pairing["parts"] and not is_unedited(asset):
            edited.setdefault(pairing["parts"][name], []).append(asset)
    if not edited:
        return model, [], []

    path = game.locate(model)
    if path is None:
        raise chararc.ArcError(f"{model} is not in the game folder")
    vfs = context.scene.albam.vfs
    root = vfs.add_real_file(APP_ID, path)
    gp_assembly, _groups = import_character(context, root)
    gp_entries = chararc.udas_entries(game.payload(model))
    warnings, files = [], {}
    created = set(gp_assembly.all_objects)
    try:
        gp_assets = {a.albam_asset.relative_path.replace("\\", "/").rsplit("/", 1)[-1]: a
                     for a in assembly_assets(gp_assembly)}
        targets = []
        for gp_name, cut_assets in sorted(edited.items()):
            gp_asset = gp_assets[gp_name]
            index = int(gp_name.rsplit(".", 1)[0].rpartition("_")[2])
            gp_bytes = gp_entries[index][1]
            keep = crossrig.weighted_bones(gp_bytes)
            elsewhere = set().union(*(crossrig.weighted_bones(d) for j, (e, d) in enumerate(gp_entries)
                                      if j != index and e == "BIN" and is_mesh_bin(d))) - keep
            parents = crossrig.gameplay_parents(gp_bytes)
            # Gameplay draws the hands in the hand parts: their bones (and the
            # fingers below them) stay out of any other part, even one that
            # touches them at the wrists (Ashley's body, bones 10/16).
            hands = crossrig.hand_bones(gp_bytes, [d for j, (e, d) in enumerate(gp_entries)
                                                   if j != index and e == "BIN" and is_mesh_bin(d)])
            new_objs = []
            for cut_asset in cut_assets:
                bone_map = crossrig.build_bone_map(bytes(cut_asset.albam_asset.original_bytes), gp_bytes)
                if bone_map.unmatched:
                    part = cut_asset.albam_asset.relative_path.replace("\\", "/").rsplit("/", 1)[-1]
                    warnings.append(f"{part}: {len(bone_map.unmatched)} of {len(bone_map.mapping)} bones "
                                    f"have no counterpart in {gp_name} and follow their parent there")
                cut_bytes = bytes(cut_asset.albam_asset.original_bytes)
                new_objs += crossrig.convert_objects(asset_meshes(cut_asset), bone_map, keep,
                                                     elsewhere, parents, hands=hands,
                                                     originals=crossrig.original_positions(cut_bytes))
            created.update(new_objs)
            if not new_objs:
                warnings.append(f"{gp_name}: nothing of the edited cutscene part is used in gameplay")
                continue
            replace_part(new_objs, gp_asset, transfer=False, convert=True, fit=True)
            targets.append(gp_asset)
        for src, dst, corners in spill_oversized_parts(gp_assembly):
            warnings.append(f"{src} was over the 65535 limit: {corners} corners moved to {dst}")
        reset_export_session()
        export_function = blender_registry.export_registry[(APP_ID, "bin")]
        stem = model.rsplit("/", 1)[-1].split(".")[0].lower()
        pack = f"{chararc._model_pack_id(model):08x}"
        for asset in targets:
            for vfile in export_function(asset):
                name = (vfile.relative_path or vfile.display_name).replace("\\", "/").rsplit("/", 1)[-1]
                if name.lower().startswith((stem + "_", pack + "_")):
                    files[name] = vfile.get_bytes() if hasattr(vfile, "get_bytes") else vfile.data_bytes
    finally:
        exportable = context.scene.albam.exportable
        created |= set(gp_assembly.all_objects)
        names = set()
        for obj in created:
            try:
                names.add(obj.name)
            except ReferenceError:      # already removed (replace_part drops the originals)
                pass
        for i in reversed(range(len(exportable.file_list))):
            item = exportable.file_list[i].bl_object
            if item is None or item.name in names:
                exportable.file_list.remove(i)
        for name in names:
            if name in bpy.data.objects:
                bpy.data.objects.remove(bpy.data.objects[name])
        for col in [gp_assembly, *gp_assembly.children_recursive]:
            if col.name in bpy.data.collections:
                bpy.data.collections.remove(col)
    extra = {}
    for name, data in cut_textures:
        base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        match = re.fullmatch(r"([0-9a-f]{8})_(\d+)\.(dds|tga)", base)
        if match:
            extra[(int(match.group(1), 16), int(match.group(2)))] = data
    localized = chararc.localize_textures(sorted(files.items()), model, game, extra)
    return model, chararc.sync_sibling_tpls(localized, model, game), warnings


def add_twins(arc, rel, target, game):
    """Apply `arc` to the other copies the catalog lists for this model
    (`twins`: Pop Star Ashley's pl15 next to pl05). Returns report lines."""
    notes = []
    for twin in (target or {}).get("twins", []):
        if not game.exists(twin):
            continue
        fills = {int(j): int(i) for j, i in (target.get("twin_fills") or {}).get(twin, {}).items()}
        missing = chararc.add_twin(arc, rel, twin, game, fills=fills)
        note = f"also applied to {twin}"
        if missing:
            note += f" (it has no copy of {', '.join(missing)})"
        notes.append(note)
    # copies with meshes of their own (Ashley's pl21): only the parts their
    # own facial animations do not drive
    for twin in (target or {}).get("layout_twins", []):
        model = twin["model"]
        if not (game.exists(model) and game.exists(twin["layout"])):
            continue
        chararc.add_layout_twin(arc, rel, model, twin["layout"], twin.get("keep", []), game)
        if any(chararc.parse_target(b.target)[1] == model for b in arc.bindings):
            notes.append(f"also applied to {model} (its face stays its own)")
    return notes


def _assembly_for(archive):
    from .assembly import ASSEMBLY_PROPERTY
    if archive is None:
        return None
    for col in bpy.data.collections:
        if col.get(ASSEMBLY_PROPERTY) == archive.display_name:
            return col
    return None


def _assembly_character(assembly):
    from .assembly import CHARACTER_PROPERTY
    return assembly.get(CHARACTER_PROPERTY) if assembly is not None else None


def default_mod_stem(char_id, target, archive_path):
    """The name a first Export Character ARC of an archive starts from: the
    character ("Leon" -> "Leon mod", Leon.arc), the file's stem when the
    catalog does not know it, and for a weapon the character and the gun
    ("Leon handgun") - a gun named after its character would be saved over
    the body mod."""
    stem = (char_id or os.path.basename(archive_path).split(".")[0]).capitalize()
    target_id = (target or {}).get("id", "")
    if char_id and target_id.startswith("weapon."):
        stem += " " + target_id.split(".", 1)[1].replace("_", " ")
    return stem


SPILL_PROPERTY = "cie.last_spill"
FLAT_PROPERTY = "cie.last_flat_shading"
UNGROUPED_PROPERTY = "cie.last_ungrouped"


def export_whole_character(assembly, keep=()):
    """[(name, bytes)] for every part of an assembly, leaving out the .bin of
    parts not edited since import (textures they changed are kept) - unless
    named in `keep` (lowercase): parts imported from an installed mod, which
    differ from the game's whatever Blender did (chararc.parts_from_installed_mod).
    Exported twice if growing a shared .tpl raised num_tpl on parts already written."""
    import json
    from .assembly import (_alt_collection_objects, assembly_assets, asset_meshes, is_unedited,
                           parts_behind_group_objects, spill_oversized_parts, sync_assembly)
    from .replace import temporarily_hidden
    # "Export only visible meshes" (the shared export option): anything
    # hidden in the viewport is hidden in game.
    visible_only = bool(getattr(bpy.context.scene.albam.export_settings, "export_visible", False))
    # Head / Body / Hands objects (simple view) are written back into the
    # game's parts first; parts they did not change stay as they are.
    # One consistent pass over every part: start from the game's .tpl files.
    from .textures import reset_export_session
    reset_export_session()
    sync_assembly(assembly, visible_only=visible_only)
    # A part edited past the 65535-corner limit of a .bin gives the rest of
    # its geometry to the other parts of its group.
    # "Don't group meshes by vertex format": accessories go whole into the
    # group's free rigidly drawn parts before anything is spilled.
    ungrouped = []
    if getattr(bpy.context.scene.albam.export_settings, "no_vf_grouping", False):
        from .assembly import ungroup_accessories
        ungrouped = ungroup_accessories(assembly, visible_only=visible_only)
        for names, dst, bone, corners in ungrouped:
            print(f"[re4uhd] {', '.join(names)}: {corners} face corners moved to {dst}, held by bone {bone}")
    assembly[UNGROUPED_PROPERTY] = json.dumps(ungrouped)
    spilled = spill_oversized_parts(assembly, visible_only=visible_only)
    for src, dst, corners in spilled:
        print(f"[re4uhd] {src}: {corners} face corners moved to {dst} (one .bin holds {0xFFFF})")
    assembly[SPILL_PROPERTY] = json.dumps(spilled)
    # Flat shaded meshes write a vertex once per face around it: said even
    # when the model fits, since in game it also shades faceted.
    from .assembly import flat_shading_note
    flat = flat_shading_note([m for a in assembly_assets(assembly) if not is_unedited(a)
                              for m in asset_meshes(a) if not visible_only or m.visible_get()])
    if flat:
        print(f"[re4uhd] NOTE: {flat}")
    assembly[FLAT_PROPERTY] = flat
    # A part past 255 weight combinations - Decimate blends weights, a spill
    # gathers several meshes' - is fitted like Replace with selection does:
    # the export used to only warn, and Leon's RE8 body (357/501/649) broke
    # into hundreds of pieces in game.
    from .replace import HIDDEN_PROPERTY, MAX_WEIGHT_MAPS, count_weight_maps, fit_weights
    alternates = _alt_collection_objects(assembly)
    for asset in assembly_assets(assembly):
        meshes = [m for m in asset_meshes(asset) if m.vertex_groups]
        if asset in alternates or asset.get(HIDDEN_PROPERTY) or not meshes:
            continue
        if count_weight_maps(meshes) > MAX_WEIGHT_MAPS:
            step, maps, influences = fit_weights(meshes)
            print(f"[re4uhd] {asset.name}: weights fitted to {maps} combinations "
                  f"(step {step}%, {influences} bones/vertex)")
    # Alternate hand poses are hidden in the viewport by design, never by the
    # modder: written as invisible triangles, Leon's hands vanished and the
    # game crashed (RE8 body mod, pl08_015/017-021).
    behind = parts_behind_group_objects(assembly) | {a.name for a in _alt_collection_objects(assembly)}
    export_function = blender_registry.export_registry[(APP_ID, "bin")]
    assets = assembly_assets(assembly)

    def export(asset):
        meshes = asset_meshes(asset)
        if visible_only and asset.name not in behind and meshes and not any(m.visible_get() for m in meshes):
            with temporarily_hidden(asset):
                return export_function(asset), True
        return export_function(asset), False

    def counts():
        return {m.name: m.data.albam_custom_properties.get_custom_properties_for_appid(APP_ID).num_tpl
                for a in assets for m in asset_meshes(a)}

    for _attempt in range(2):
        before = counts()
        files = {}
        skipped = []
        for asset in assets:
            vfiles, forced_hidden = export(asset)
            unedited = is_unedited(asset) and not forced_hidden
            own = asset.albam_asset.relative_path.replace("\\", "/").lstrip("/").lower()
            for vfile in vfiles:
                # Entries keep their path inside the archive: a .udas entry's
                # is just "pl00_005.bin", a cutscene part's is
                # "event/model/ev0000/ev0001.bin".
                name = (vfile.relative_path or vfile.display_name).replace("\\", "/").lstrip("/")
                if unedited and name.lower() == own and name.rpartition("/")[2].lower() not in keep:
                    skipped.append(name)
                    continue
                files[name] = vfile.get_bytes() if hasattr(vfile, "get_bytes") else vfile.data_bytes
        if counts() == before:
            break
    return sorted(files.items()), skipped


@blender_registry.register_blender_type
class ALBAM_OT_ExportCharacterArc(bpy.types.Operator):
    """Save the edited character as an RE4 UHD character package (.arc),
    optionally also as a Fluffy Mod Manager mod"""
    bl_idname = "albam.export_character_arc"
    bl_label = "Export Character ARC"

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", maxlen=1024)  # noqa: F821
    filter_glob: bpy.props.StringProperty(default="*.arc", options={"HIDDEN"})  # noqa: F821
    mod_name: bpy.props.StringProperty(name="Name", default="")  # noqa: F821
    author: bpy.props.StringProperty(name="Author", default="")  # noqa: F821
    mod_version: bpy.props.StringProperty(name="Version", default="1.0.0")  # noqa: F821
    description: bpy.props.StringProperty(name="Description", default="")  # noqa: F821
    make_fmm: bpy.props.BoolProperty(  # noqa: F821
        name="Fluffy Mod Manager mod", default=True,
        description="Also write a ready-to-install mod folder next to the .arc "
                    "(copy it into Fluffy's Games\\RE4\\Mods)")
    screenshot: bpy.props.StringProperty(name="Screenshot", subtype="FILE_PATH", default="")  # noqa: F821
    also_gameplay: bpy.props.BoolProperty(  # noqa: F821
        name="Also apply to gameplay", default=True,
        description="A cutscene model the catalog pairs with a gameplay model (Ashley): the edit "
                    "goes to the gameplay model too, its weights renumbered to the gameplay skeleton")
    compress_fmm: bpy.props.BoolProperty(  # noqa: F821
        name="Compress for release", default=False,
        description="Compress the Fluffy mod's game files: about half the size, but the export "
                    "takes much longer. Leave off while testing; turn on for the version you share")

    @classmethod
    def poll(cls, context):
        archive = _selected_archive(context)
        if not (archive and archive.app_id == APP_ID and archive.absolute_path):
            return False
        return bool(_assembly_for(archive) or export_files_for_archive(context, archive))

    def invoke(self, context, event):  # pragma: no cover
        archive = _selected_archive(context)
        _bio4, rel = chararc.bio4_relative(archive.absolute_path)
        char = _assembly_character(_assembly_for(archive))
        char_id, target = chararc.catalog_lookup(rel or "", char_id=char)
        stem = default_mod_stem(char_id, target, archive.absolute_path)
        remembered = _remembered(context, rel)
        if remembered:
            # Exporting the same mod again: same file, same details - the
            # file browser opens on the previous .arc, ready to overwrite.
            for key, value in remembered.items():
                if hasattr(self, key):
                    setattr(self, key, value)
        else:
            if not self.mod_name:
                self.mod_name = f"{stem} mod"
            self.filepath = f"{stem}.arc"
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def draw(self, context):  # pragma: no cover
        layout = self.layout
        for prop in ("mod_name", "author", "mod_version", "description"):
            layout.prop(self, prop)
        layout.separator()
        layout.prop(self, "make_fmm")
        if self.make_fmm:
            layout.prop(self, "screenshot")
            layout.prop(self, "compress_fmm")
        archive = _selected_archive(context)
        if archive and _assembly_for(archive):
            layout.label(text="Whole character: only edited parts are packaged", icon="INFO")
            # The shared export setting (Export options), shown here too: in
            # RE4 it puts accessories in parts of their own, see
            # assembly.ungroup_accessories.
            layout.prop(context.scene.albam.export_settings, "no_vf_grouping",
                        text="Don't group meshes by vertex format (accessories in their own parts)")
            _bio4, rel = chararc.bio4_relative(archive.absolute_path or "")
            char = _assembly_character(_assembly_for(archive))
            if (chararc.catalog_lookup(rel or "", char_id=char)[1] or {}).get("gameplay"):
                layout.prop(self, "also_gameplay")

    def execute(self, context):
        try:
            report = self._execute(context)
        except Exception:
            handle_operator_exception(self, "Export Character ARC failed")
            return {"CANCELLED"}
        self.report({"INFO"}, report)
        return {"FINISHED"}

    def _execute(self, context):
        from .fluffy import remember_mods_dir
        # Saving into Fluffy's Mods folder tells albam where Fluffy keeps the
        # originals of what its mods replaced - read below instead of a mod.
        remember_mods_dir(os.path.dirname(bpy.path.abspath(self.filepath) or "."))
        archive = _selected_archive(context)
        bio4, rel = chararc.bio4_relative(archive.absolute_path)
        if bio4 is None:
            raise chararc.ArcError(
                f"{archive.absolute_path} is not inside a game BIO4 folder. A character "
                f"package stores only what changed, so the model must be imported from "
                f"the install it will be applied to.")
        game = chararc.GameFiles(bio4)
        assembly = _assembly_for(archive)
        char_id, target = chararc.catalog_lookup(rel, char_id=_assembly_character(assembly))
        contexts = target["contexts"] if target else ["unknown"]
        meta = {
            "id": f"{(char_id or 'unknown')}.{self.mod_name.strip().lower().replace(' ', '_') or 'mod'}",
            "name": self.mod_name or os.path.basename(self.filepath),
            "author": self.author,
            "version": self.mod_version,
            "description": self.description,
            "character": char_id or "unknown",
            "catalog_version": chararc.load_catalog().get("version"),
            "source_archive": rel,
        }
        skipped = []
        gameplay_notes = []
        if assembly is not None:
            exported, skipped = export_whole_character(
                assembly, keep=chararc.parts_from_installed_mod(game, rel))
        else:
            exported = [(item.relative_path or item.display_name, item.get_bytes())
                        for item in export_files_for_archive(context, archive)]
            exported = drop_unused_new_textures(exported, game)
        if rel.lower().endswith(".evd"):
            if not target or not target.get("cutscenes"):
                raise chararc.ArcError(f"{rel} is not a cutscene of a character the catalog knows")
            meta["source_archive"] = rel
            arc = chararc.build_cutscene_from_exports(meta, target, rel, exported, game)
            if self.also_gameplay and target.get("gameplay") and assembly is not None:
                # Imports the gameplay model: VFS items fetched above are stale after this.
                gp_rel, gp_exported, gp_warnings = gameplay_exports(context, assembly, target, game,
                                                                    cut_textures=exported)
                gameplay_notes = list(gp_warnings)
                gp_exported = drop_unused_new_textures(gp_exported, game)
                if gp_exported:
                    _c, gp_target = chararc.catalog_lookup(gp_rel)
                    gp_exported, carry_note = chararc.carry_installed_textures(gp_exported, gp_rel, game)
                    gameplay_notes += [carry_note] if carry_note else []
                    gp_exported, hands_note = apply_sw_weapon_hands(gp_exported, gp_rel, gp_target, game)
                    gameplay_notes += [hands_note] if hands_note else []
                    gp_arc = chararc.build_from_exports(
                        meta, gp_rel, gp_exported, game,
                        contexts=(gp_target or {}).get("contexts", contexts))
                    gameplay_notes += [f"gameplay: {gp_rel}"] + add_twins(gp_arc, gp_rel, gp_target, game)
                    arc = chararc.merge_arcs(meta, [arc, gp_arc])
        else:
            exported = [(os.path.basename(n), d) for n, d in exported]
            if (target or {}).get("tpl_overrides"):     # a character whose head .tpl files are siblings
                exported = chararc.sync_sibling_tpls(exported, rel, game)
            # imported with a mod installed: the textures it added ride along
            exported, carry_note = chararc.carry_installed_textures(exported, rel, game)
            gameplay_notes += [carry_note] if carry_note else []
            # images bound on another character's pack (a part replaced with
            # one imported from another model) go into this model's pack
            exported = chararc.localize_new_textures(exported, rel, game)
            exported, hands_note = apply_sw_weapon_hands(exported, rel, target, game)
            gameplay_notes += [hands_note] if hands_note else []
            # a repainted gun: its small copy in the attache case too
            exported, case_note = apply_case_textures(exported, rel, target, game)
            gameplay_notes += [case_note] if case_note else []
            arc = chararc.build_from_exports(meta, rel, exported, game, contexts=contexts)
            # a reshaped gun: its model in the attache case too
            case_model_note = add_case_models(arc, exported, rel, target, game, contexts)
            gameplay_notes += [case_model_note] if case_model_note else []
            # a reshaped or repainted gun: the model examined from the case too
            examine_note = add_examine_models(arc, exported, rel, target, game, contexts)
            gameplay_notes += [examine_note] if examine_note else []
            # and the gun the character holds on the inventory screen
            menu_note = add_menu_models(arc, exported, rel, target, game, contexts)
            gameplay_notes += [menu_note] if menu_note else []
        twin_notes = []
        if arc.bindings and rel.lower().endswith(".udas"):
            twin_notes = add_twins(arc, rel, target, game)
        if not arc.bindings:
            raise chararc.ArcError("nothing differs from the install: there is nothing to package")
        errors, _warnings = chararc.validate_arc(arc)
        if errors:
            raise chararc.ArcError("; ".join(errors))
        data = chararc.write_arc(arc)
        path = bpy.path.ensure_ext(bpy.path.abspath(self.filepath), ".arc")
        with open(path, "wb") as f:
            f.write(data)
        _remember(context, rel, {"filepath": path, "mod_name": self.mod_name, "author": self.author,
                                 "mod_version": self.mod_version, "description": self.description,
                                 "make_fmm": self.make_fmm, "screenshot": self.screenshot})
        # compress_fmm is not remembered: a release build is a one-off, and
        # the next test export should be fast again.
        message = (f"Wrote {os.path.basename(path)}: {len(arc.bindings)} changes, "
                   f"{len(data) // 1024} KB")
        if skipped:
            message += f", {len(skipped)} unedited parts left out"
        for note in twin_notes + gameplay_notes:
            message += "; " + note
        if assembly is not None:
            import json
            for src, dst, corners in json.loads(assembly.get(SPILL_PROPERTY, "[]")):
                message += f"; {src} was over the 65535 limit: {corners} corners moved to {dst}"
            for names, dst, bone, corners in json.loads(assembly.get(UNGROUPED_PROPERTY, "[]")):
                message += f"; {', '.join(names)} moved whole to {dst} (held by bone {bone})"
            if assembly.get(FLAT_PROPERTY):
                message += "; NOTE: " + assembly[FLAT_PROPERTY]
        if self.make_fmm:
            fmm_dir = chararc.fmm_mod_dir(path, meta["name"])
            screenshot = bpy.path.abspath(self.screenshot) if self.screenshot else None
            files = {chararc.parse_target(b.target)[1] for b in arc.bindings}
            if len(files) <= BACKGROUND_THRESHOLD:
                baked = chararc.bake([chararc.read_arc(data)], game)
                for note in chararc.fit_texture_budget(baked.outputs, game):
                    print(f"[re4uhd] {note}")
                    message += "; " + note
                for note in fit_case_budget(baked.outputs, game):
                    print(f"[re4uhd] {note}")
                    message += "; " + note
                chararc.write_fmm_mod(baked.outputs, game, meta, fmm_dir, screenshot_path=screenshot,
                                      compress=self.compress_fmm)
                message += f"; Fluffy mod: {fmm_dir}"
                for rel_heavy, size in chararc.heavy_models(baked.outputs):
                    budget = chararc.geometry_budget(rel_heavy, baked.outputs[rel_heavy], game)
                    keep = (f" - keep about {budget[0] * 100:.0f}% of the edited parts' geometry "
                            f"(Decimate)" if budget else "")
                    warning = (f"WARNING: {rel_heavy} is {size:.2f} MB; models up to "
                               f"{chararc.TESTED_SAFE_MODEL_MB} MB played fine in game, and at "
                               f"{chararc.CRASHED_MODEL_MB} MB the knife and checkpoint restarts "
                               f"crashed{keep}. Hiding the loose head part (entry 008 in Leon's "
                               f"and Ada's models, Hide part in game) frees about 0.3 MB. Memory "
                               f"patches made by modders raise the limit")
                    print(f"[re4uhd] {warning}")
                    message += "; " + warning
            else:
                log = start_background_fmm(path, bio4, fmm_dir, screenshot, compress=self.compress_fmm)
                message += (f"; building the Fluffy mod ({len(files)} game files) in the "
                            f"background - progress in {log}")
        return message


REMEMBER_PROPERTY = "albam_re4uhd_character_arc_exports"


def _remembered(context, rel):
    """What the last Export Character ARC of `rel` used, saved in the .blend."""
    import json
    try:
        return json.loads(context.scene.get(REMEMBER_PROPERTY, "{}")).get(rel or "", {})
    except (ValueError, TypeError):
        return {}


def _remember(context, rel, values):
    import json
    try:
        saved = json.loads(context.scene.get(REMEMBER_PROPERTY, "{}"))
    except (ValueError, TypeError):
        saved = {}
    saved[rel or ""] = values
    context.scene[REMEMBER_PROPERTY] = json.dumps(saved)


# Baking means decompressing every game file a package touches; a cutscene
# package touches ~140 .evd archives and their packs, minutes of work, so it
# runs in a separate process and Blender stays usable.
BACKGROUND_THRESHOLD = 12


def start_background_fmm(arc_path, bio4, fmm_dir, screenshot=None, compress=True):
    """Run chararc_cli.py (bpy-free) in a child Python that sees the same
    modules this Blender does; returns the progress log path."""
    import subprocess
    import sys
    log = os.path.splitext(arc_path)[0] + ".fmm-build.log"
    script = os.path.join(os.path.dirname(__file__), "chararc_cli.py")
    args = [sys.executable, script, "fmm", arc_path, bio4, fmm_dir, log]
    if screenshot:
        args.append(screenshot)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p),
               ALBAM_FMM_COMPRESS="1" if compress else "0")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(args, env=env, creationflags=flags, close_fds=True)
    return log
