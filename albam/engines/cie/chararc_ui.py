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


def _assembly_for(archive):
    from .assembly import ASSEMBLY_PROPERTY
    if archive is None:
        return None
    for col in bpy.data.collections:
        if col.get(ASSEMBLY_PROPERTY) == archive.display_name:
            return col
    return None


def export_whole_character(assembly):
    """[(name, bytes)] for every part of an assembly, leaving out the .bin of
    parts not edited since import (textures they changed are kept). Exported
    twice if growing a shared .tpl raised num_tpl on parts already written."""
    from .assembly import assembly_assets, asset_meshes, is_unedited
    export_function = blender_registry.export_registry[(APP_ID, "bin")]
    assets = assembly_assets(assembly)

    def counts():
        return {m.name: m.data.albam_custom_properties.get_custom_properties_for_appid(APP_ID).num_tpl
                for a in assets for m in asset_meshes(a)}

    for _attempt in range(2):
        before = counts()
        files = {}
        skipped = []
        for asset in assets:
            unedited = is_unedited(asset)
            for vfile in export_function(asset):
                name = os.path.basename(vfile.relative_path or vfile.display_name)
                if unedited and name.lower() == os.path.basename(asset.albam_asset.relative_path).lower():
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

    @classmethod
    def poll(cls, context):
        archive = _selected_archive(context)
        if not (archive and archive.app_id == APP_ID and archive.absolute_path):
            return False
        return bool(_assembly_for(archive) or _selected_export_files(context))

    def invoke(self, context, event):  # pragma: no cover
        archive = _selected_archive(context)
        _bio4, rel = chararc.bio4_relative(archive.absolute_path)
        char_id, _target = chararc.catalog_lookup(rel or "")
        stem = (char_id or os.path.basename(archive.absolute_path).split(".")[0]).capitalize()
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
            exported = [(item.display_name, item.get_bytes()) for item in _selected_export_files(context)]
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
        message = (f"Wrote {os.path.basename(path)}: {len(arc.bindings)} changes, "
                   f"{len(data) // 1024} KB")
        if skipped:
            message += f", {len(skipped)} unedited parts left out"
        if self.make_fmm:
            fmm_dir = os.path.join(os.path.dirname(path), f"{meta['name']} (Fluffy Mod Manager)",
                                   meta["name"])
            baked = chararc.bake([chararc.read_arc(data)], game)
            screenshot = bpy.path.abspath(self.screenshot) if self.screenshot else None
            chararc.write_fmm_mod(baked.outputs, game, meta, fmm_dir, screenshot_path=screenshot)
            message += f"; Fluffy mod: {fmm_dir}"
        return message
