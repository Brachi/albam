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

import bpy

from ...registry import blender_registry
from ...blender_ui.error_handling import handle_operator_exception
from . import chararc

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


def _assembly_for(archive):
    from .assembly import ASSEMBLY_PROPERTY
    if archive is None:
        return None
    for col in bpy.data.collections:
        if col.get(ASSEMBLY_PROPERTY) == archive.display_name:
            return col
    return None


SPILL_PROPERTY = "cie.last_spill"


def export_whole_character(assembly):
    """[(name, bytes)] for every part of an assembly, leaving out the .bin of
    parts not edited since import (textures they changed are kept). Exported
    twice if growing a shared .tpl raised num_tpl on parts already written."""
    import json
    from .assembly import (assembly_assets, asset_meshes, is_unedited, parts_behind_group_objects,
                           spill_oversized_parts, sync_assembly)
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
    spilled = spill_oversized_parts(assembly, visible_only=visible_only)
    for src, dst, corners in spilled:
        print(f"[re4uhd] {src}: {corners} face corners moved to {dst} (one .bin holds {0xFFFF})")
    assembly[SPILL_PROPERTY] = json.dumps(spilled)
    behind = parts_behind_group_objects(assembly)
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
                if unedited and name.lower() == own:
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
        char_id, _target = chararc.catalog_lookup(rel or "")
        stem = (char_id or os.path.basename(archive.absolute_path).split(".")[0]).capitalize()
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
        char_id, target = chararc.catalog_lookup(rel)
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
        assembly = _assembly_for(archive)
        skipped = []
        if assembly is not None:
            exported, skipped = export_whole_character(assembly)
        else:
            exported = [(item.relative_path or item.display_name, item.get_bytes())
                        for item in export_files_for_archive(context, archive)]
            exported = drop_unused_new_textures(exported, game)
        if rel.lower().endswith(".evd"):
            if not target or not target.get("cutscenes"):
                raise chararc.ArcError(f"{rel} is not a cutscene of a character the catalog knows")
            meta["source_archive"] = rel
            arc = chararc.build_cutscene_from_exports(meta, target, rel, exported, game)
        else:
            exported = [(os.path.basename(n), d) for n, d in exported]
            arc = chararc.build_from_exports(meta, rel, exported, game, contexts=contexts)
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
        if assembly is not None:
            import json
            for src, dst, corners in json.loads(assembly.get(SPILL_PROPERTY, "[]")):
                message += f"; {src} was over the 65535 limit: {corners} corners moved to {dst}"
        if self.make_fmm:
            fmm_dir = chararc.fmm_mod_dir(path, meta["name"])
            screenshot = bpy.path.abspath(self.screenshot) if self.screenshot else None
            files = {chararc.parse_target(b.target)[1] for b in arc.bindings}
            if len(files) <= BACKGROUND_THRESHOLD:
                baked = chararc.bake([chararc.read_arc(data)], game)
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
