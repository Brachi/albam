"""Blender operator: Export Character ARC (RE4 UHD).

Takes the model archive selected in the import VFS and the export root
selected in the export VFS - exactly what Pack item takes - and writes an
R4CA character package (see chararc.py) instead of rewriting game files.
Only the entries and textures that differ from the install are stored.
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


@blender_registry.register_blender_type
class ALBAM_OT_ExportCharacterArc(bpy.types.Operator):
    """Save the exported model and textures as an RE4 UHD character package (.arc)"""
    bl_idname = "albam.export_character_arc"
    bl_label = "Export Character ARC"

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", maxlen=1024)  # noqa: F821
    filter_glob: bpy.props.StringProperty(default="*.arc", options={"HIDDEN"})  # noqa: F821
    mod_name: bpy.props.StringProperty(name="Name", default="")  # noqa: F821
    author: bpy.props.StringProperty(name="Author", default="")  # noqa: F821
    mod_version: bpy.props.StringProperty(name="Version", default="1.0.0")  # noqa: F821
    description: bpy.props.StringProperty(name="Description", default="")  # noqa: F821

    @classmethod
    def poll(cls, context):
        archive = _selected_archive(context)
        return bool(archive and archive.app_id == APP_ID and archive.absolute_path and
                    _selected_export_files(context))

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
        exported = [(item.display_name, item.get_bytes()) for item in _selected_export_files(context)]
        arc = chararc.build_from_exports(meta, rel, exported, game, contexts=contexts)
        if not arc.bindings:
            raise chararc.ArcError("nothing differs from the install: there is nothing to package")
        errors, _warnings = chararc.validate_arc(arc)
        if errors:
            raise chararc.ArcError("; ".join(errors))
        data = chararc.write_arc(arc)
        path = bpy.path.ensure_ext(self.filepath, ".arc")
        with open(path, "wb") as f:
            f.write(data)
        return (f"Wrote {os.path.basename(path)}: {len(arc.bindings)} changes, "
                f"{len(data) // 1024} KB, contexts {sorted(set(contexts))}")
