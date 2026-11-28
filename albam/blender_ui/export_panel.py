import time
import os
import warnings
import bpy

from .error_handling import handle_operator_exception
from ..exceptions import AlbamExportWarning
from ..registry import blender_registry
from ..vfs import (
    ALBAM_OT_VirtualFileSystemSaveFileBase,
    ALBAM_OT_VirtualFileSystemCollapseToggleBase,
    ALBAM_OT_VirtualFileSystemRemoveRootVFileBase,
    VirtualFileSystemBase,
    _extension_from_name,
    root_fs,
)
from .import_panel import ALBAM_UL_VirtualFileSystemUIBase


@blender_registry.register_blender_prop_albam(name="export_settings")
class AlbamExportSettings(bpy.types.PropertyGroup):
    # remove suffix added by blender when there are duplicate material names.
    # e.g. rename pl_skin.001 to pl_skin at export time.
    # Mostly useful for import-export tests to be able to compare exported vs original,
    # since many models can share a name and the blender database
    # is not cleaned in each test.
    remove_duplicate_materials_suffix: bpy.props.BoolProperty(default=True)
    export_visible: bpy.props.BoolProperty(default=False)
    force_lod255: bpy.props.BoolProperty(default=False)
    # On by default (#281): copying the source skeleton under edited meshes
    # writes a file that only breaks once the game animates it.
    export_bones: bpy.props.BoolProperty(
        default=True,
        description="Write the skeleton from the armature: bone positions, parents, "  # noqa: F722
                    "animation ids and mirrors. Off copies the source file's skeleton "
                    "and ignores any rig edits",
    )
    no_vf_grouping: bpy.props.BoolProperty(
        default=False)  # dd weapons and armor requires it
    force_max_num_weights: bpy.props.BoolProperty(default=False)
    algorithm: bpy.props.EnumProperty(
        name="Algorithm Choice",
        description="BVH Construction Algorithm.",  # noqa: F722
        items=[("hybrid", "Hybrid",  # noqa: 821
                "Uses a hybrid algorithm combining those listed for different tri counts (Recommended).", 0),
               ("kdtree", "Naive KD-Tree", "Top-Down Median Split KD-Tree.", 1),  # noqa: 821
               ("split", "Space Bisecting Planes",  # noqa: 821
                "Top-Down Linear search for optimal set bisection.", 2),
               ("aproxcluster", "Aproximate Agglomerative Clustering",# noqa: 821
                "Approximation of Exact Agglomerative Clustering.", 3),
               ("exactcluster", "Exact Agglomerative Clustering",  # noqa: 821
                "Bottom-Up clusters that minimize the metric (Only Recommended when all meshes have"
                " low tri counts).", 4),
               ],
        default="hybrid")  # noqa F821
    metric: bpy.props.EnumProperty(
        name="Metric Choice",
        description="BVH Construction Metric to optimize.",
        items=[("sah", "SAH Metric", "Surface Area Heuristic.", 0),  # noqa F821
               ("epo", "SAH+EPO Metric",   # noqa F821
                "End Point Overlap + Surface Area Heuristic.", 1),
               ],
        default="sah")  # noqa F821
    mode: bpy.props.EnumProperty(
        name="KD-Tree Planes",
        description="KD-Tree Plane Axis.",
        items=[("capcom", "CAPCOM", "X/Z Planes as Candidates.", 0),  # noqa F821
               ("normal", "Traditional", "X/Y/Z Plane as Candidates.", 1),  # noqa F821
               ],
        default="capcom")  # noqa F821
    partition: bpy.props.EnumProperty(
        name="Space Bisection Split Plane Choice",
        description="Split Plane Method.",
        items=[("morton", "Morton Digit Change",  # noqa F821
                "Selects the point where the sign of the morton encoding changes.", 0),
               ("metric", "Optimize Metric",  # noqa F821
                "Select the point that optimizes the metric.", 1),
               ],
        default="metric")
    far_file_name: bpy.props.StringProperty(name="New Name")  # noqa: F722
    far_add_new: bpy.props.BoolProperty(default=False)
    export_autofix: bpy.props.BoolProperty(default=False)
    remove_unused_textures: bpy.props.BoolProperty(default=False)


@blender_registry.register_blender_prop
class ExportableItem(bpy.types.PropertyGroup):
    # FIXME: hook to remove from list when object is deleted
    bl_object: bpy.props.PointerProperty(type=bpy.types.ID)

    @property
    def display_name(self):
        if not self.bl_object:
            return "Object missing"
        return self.bl_object.name

    @property
    def is_bl_object_missing(self):
        if not self.bl_object:
            return True
        if self.bl_object and self.bl_object.name not in bpy.context.scene.objects:
            return True
        return False


@blender_registry.register_blender_prop_albam(name="exportable")
class ExportableItems(bpy.types.PropertyGroup):
    file_list: bpy.props.CollectionProperty(type=ExportableItem)
    file_list_selected_index: bpy.props.IntProperty()


@blender_registry.register_blender_prop_albam(name="exported")
class ExportedItems(VirtualFileSystemBase, bpy.types.PropertyGroup):
    VFS_ID = "exported"


@blender_registry.register_blender_type
class ALBAM_UL_ExportableObjects(bpy.types.UIList):

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.display_name)

    def filter_items(self, context, data, propname):
        item_list = getattr(data, propname)

        filtered = []
        for idx, item in enumerate(item_list):
            if not item.is_bl_object_missing:
                filtered.append(self.bitflag_filter_item)
            else:
                filtered.append(0)
        return filtered, []


@blender_registry.register_blender_type
class ALBAM_OT_RemoveExportableItem(bpy.types.Operator):
    "Remove exportable the item from the list"
    bl_idname = "albam.remove_exportable_item"
    bl_label = "Remove Exportable Item"

    def execute(self, context):
        exportable = context.scene.albam.exportable
        index = exportable.file_list_selected_index
        exportable.file_list.remove(index)
        return {'FINISHED'}

    @classmethod
    def poll(cls, context):
        exportable = context.scene.albam.exportable
        file_list = exportable.file_list
        index = exportable.file_list_selected_index
        item = ALBAM_OT_Export.get_selected_item(context)
        if item and item.is_bl_object_missing:
            return False
        if len(file_list) > 0 and 0 <= index < len(file_list):
            return True
        return False


@blender_registry.register_blender_type
class ALBAM_PT_ExportSection(bpy.types.Panel):
    bl_category = "Albam [Beta]"
    bl_idname = "ALBAM_PT_ExportSection"
    bl_label = "Export"
    bl_region_type = "UI"
    bl_space_type = "VIEW_3D"

    def draw(self, context):
        self.layout.separator()
        self.layout.separator()
        split = self.layout.split(factor=0.1)
        col = split.column()
        col.operator("albam.remove_exportable_item", icon="X", text="")
        col = split.column()
        col.template_list(
            "ALBAM_UL_ExportableObjects",
            "",
            context.scene.albam.exportable,
            "file_list",
            context.scene.albam.exportable,
            "file_list_selected_index",
            sort_lock=True,
            rows=1,
            maxrows=3,
        )
        row = self.layout.row()
        row.operator("wm.export_options", icon="OPTIONS", text="")
        row.operator("albam.export", text="Export")


@blender_registry.register_blender_type
class ALBAM_WM_OT_ExportOptions(bpy.types.Operator):
    """Set settings for exporting"""
    bl_label = "Export Options"
    bl_idname = "wm.export_options"

    def execute(self, context):
        return {'FINISHED'}

    def draw(self, context):
        export_settings = context.scene.albam.export_settings
        layout = self.layout
        layout.prop(export_settings, "export_visible",
                    text="Export only visible meshes")
        layout.prop(export_settings,
                    "force_lod255",
                    text="Set LOD ID = 255 (always visible) for exported meshes")
        layout.prop(export_settings, "export_bones", text="Export edited bones")
        layout.prop(export_settings, "export_autofix", text="Make no mistakes")
        layout.prop(export_settings, "remove_unused_textures",
                    text="Remove orphaned textures from arc")
        layout.label(text="Dragon's Dogma export hacks")
        layout.prop(export_settings, "no_vf_grouping",
                    text="Don't group meshes by vertex format")
        layout.prop(export_settings, "force_max_num_weights",
                    text="Set max weigth always more that 4")
        layout.label(text="SBC generation")
        layout.prop(export_settings, "algorithm")
        layout.prop(export_settings, "metric")
        layout.prop(export_settings, "mode")
        layout.prop(export_settings, "partition")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)


@blender_registry.register_blender_type
class ALBAM_PT_FileExplorer2(bpy.types.Panel):
    bl_category = "Albam [Beta]"
    bl_idname = "ALBAM_PT_FileExplorer2"
    bl_label = "File Explorer2"
    bl_options = {"HIDE_HEADER"}
    bl_parent_id = "ALBAM_PT_ExportSection"
    bl_region_type = "UI"
    bl_space_type = "VIEW_3D"

    def draw(self, context):
        self.layout.separator()
        self.layout.separator()
        split = self.layout.split(factor=0.1)
        col = split.column()
        col.operator("albam.save_file_exported", icon="SORT_ASC", text="")
        col.operator("albam.pack", icon="PACKAGE", text="")
        col.operator("albam.patch", icon="FILE_REFRESH", text="")
        col.operator("albam.find_and_replace", icon="ZOOM_ALL", text="")
        col.operator("albam.remove_exported", icon="X", text="")
        if context.scene.albam.apps.app_selected == "re4uhd":
            # RE4 UHD only: package the exported model as a character .arc
            # instead of rewriting game files (engines/cie/chararc_ui.py).
            col.operator("albam.export_character_arc", icon="OUTLINER_OB_ARMATURE", text="")
        col = split.column()
        col.template_list(
            "ALBAM_UL_ExportedFileList",
            "",
            context.scene.albam.exported,
            "file_list",
            context.scene.albam.exported,
            "file_list_selected_index",
            sort_lock=True,
            rows=8,
        )
        self.layout.row()
        self.layout.row()


@blender_registry.register_blender_type
class ALBAM_OT_VirtualFileSystemSaveFileExported(
        ALBAM_OT_VirtualFileSystemSaveFileBase, bpy.types.Operator):
    """Save an exported resource as a file"""
    bl_idname = "albam.save_file_exported"
    bl_label = "Save files"
    VFS_ID = "exported"


@blender_registry.register_blender_type
class ALBAM_OT_VirtualFileSystemExportedCollapseToggle(
        ALBAM_OT_VirtualFileSystemCollapseToggleBase, bpy.types.Operator):
    bl_idname = "albam.file_item_exported_collapse_toggle"
    bl_label = "ALBAM_OT_VirtualFileSystemExportedCollapseToggle"
    VFS_ID = "exported"
    NODES_CACHE = {}


@blender_registry.register_blender_type
class ALBAM_UL_ExportedFileList(ALBAM_UL_VirtualFileSystemUIBase, bpy.types.UIList):
    collapse_toggle_operator_cls = ALBAM_OT_VirtualFileSystemExportedCollapseToggle


@blender_registry.register_blender_type
class ALBAM_OT_Export(bpy.types.Operator):
    """Export selected item"""
    bl_idname = "albam.export"
    bl_label = "Export item"

    def execute(self, context):  # pragma: no cover
        item = self.get_selected_item(context)
        active_object = bpy.context.active_object
        if active_object:
            bpy.ops.object.mode_set(mode='OBJECT')
        # Non-fatal export checks (e.g. #375's Group ID check) use
        # warnings.warn(..., AlbamExportWarning) rather than raising, since
        # export is meant to finish - overriding showwarning is the only way
        # to surface those to the user without threading a report callback
        # through every export function this calls. A third-party library's
        # own unrelated warnings.warn() (numpy, PIL, ...) must not get
        # reported to the user as if it were an export-correctness notice,
        # so only AlbamExportWarning is captured here - everything else is
        # forwarded to Python's normal warning display (the console), same
        # as if this block didn't exist.
        caught = []
        original_showwarning = warnings.showwarning

        def _capture_or_forward(message, category, filename, lineno, file=None, line=None):
            if issubclass(category, AlbamExportWarning):
                caught.append(message)
            else:
                original_showwarning(message, category, filename, lineno, file, line)

        with warnings.catch_warnings():
            warnings.simplefilter("always", AlbamExportWarning)
            warnings.showwarning = _capture_or_forward
            try:
                self._execute(context, item)
            except Exception:
                handle_operator_exception(self, "Export failed")
                return {"CANCELLED"}
        # Reported last (after the INFO below) so it's the one left showing
        # in the status bar, which only ever displays the most recent report
        # of the operator call - reporting it first would let 'Export
        # successful' immediately bury it. All caught warnings are combined
        # into one report, since the status bar only shows the last call -
        # reporting them one at a time would hide every warning but the one
        # mesh that happened to be checked last.
        self.report({'INFO'}, 'Export successful')
        if caught:
            self.report({'WARNING'}, "; ".join(str(message) for message in caught))
        return {"FINISHED"}

    @staticmethod
    def _execute(context, item):
        asset = item.bl_object.albam_asset
        bl_obj = item.bl_object
        app_id = asset.app_id
        export_function = blender_registry.export_registry[(
            asset.app_id, asset.extension)]
        vfiles = export_function(item.bl_object)

        root_id = f"{app_id}-{bl_obj.name}-{round(time.time())}"
        vfs = context.scene.albam.exported
        vfs.add_export_root(app_id, root_id, vfiles)

    @classmethod
    def poll(cls, context):
        item = cls.get_selected_item(context)
        if not item or not item.bl_object or item.is_bl_object_missing:
            return False
        albam_asset = item.bl_object.albam_asset
        if (albam_asset.app_id, albam_asset.extension) not in blender_registry.exportable_extensions:
            return False
        return True

    @staticmethod
    def get_selected_item(context):
        if len(context.scene.albam.exportable.file_list) == 0:
            return None
        index = context.scene.albam.exportable.file_list_selected_index
        try:
            item = context.scene.albam.exportable.file_list[index]
        except IndexError:
            # list might have been cleared and index is outdated
            return
        return item


ORIGINAL_BACKUP_SUFFIX = ".albam-orig"


def _backup_original(path):
    """Copy `path` to `path` + ORIGINAL_BACKUP_SUFFIX before it is replaced,
    unless it does not exist or a backup already does (the first copy is the
    original; later ones would be albam's own output). Returns the backup's
    path when one was made, else None. The game opens files by exact name, so
    the copy sitting beside the original is never loaded in its place."""
    import shutil
    if not os.path.isfile(path):
        return None
    backup = path + ORIGINAL_BACKUP_SUFFIX
    if os.path.exists(backup):
        return None
    shutil.copy2(path, backup)
    return backup


@blender_registry.register_blender_type
class ALBAM_OT_Pack(bpy.types.Operator):
    """Save resources as a new archive"""
    FILEPATH = bpy.props.StringProperty(
        name="File Path",
        description="Filepath used for exporting the file",
        maxlen=1024,
        subtype='FILE_PATH',
    )

    bl_idname = "albam.pack"
    bl_label = "Pack item"
    filepath: FILEPATH

    def invoke(self, context, event):  # pragma: no cover
        vfs = context.scene.albam.vfs
        index = vfs.file_list_selected_index
        item = vfs.file_list[index]
        if item.is_archive:
            parent_node = item.display_name
        else:
            # Ancestor 0 is the root node; its display_name is the archive's
            # own file name - the root's `name` isn't (it's app-id-prefixed,
            # and suffixed when two roots share a display name).
            parent_node = vfs.file_list[item.tree_node_ancestors[0].node_id].display_name
        self.filepath = parent_node
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            self._execute(context)
        except Exception:
            handle_operator_exception(self, "Pack failed")
            return {"CANCELLED"}
        return {"FINISHED"}

    def _execute(self, context):
        # FIXME don't import function here, use method in archive type
        # necessary for kaitaistruct unavailable when registering
        # blender types
        from ..engines.mtfw.arc_fs import origin_arc_path
        vfs_i = context.scene.albam.vfs
        index_i = vfs_i.file_list_selected_index
        item_i = vfs_i.file_list[index_i]
        if item_i.is_archive:
            if item_i.fs_key:
                # Resolves correctly whether this root is a single
                # ArcFS-wrapped .arc (always returns that arc's own path) or
                # a whole MTFW_FS game-folder root (resolves the specific
                # .arc this path actually came from) - see origin_arc_path.
                # origin_arc_path answers only for ArcFS/MTFW_FS, so anything
                # else (LfsFS) falls back to the root's own path.
                path_i = origin_arc_path(root_fs(item_i), item_i.fs_path) or item_i.absolute_path
                if not path_i:
                    self.report({'ERROR'}, "Selected archive isn't backed by a packed file")
                    return
            else:
                path_i = item_i.absolute_path
        else:
            # The root node this item came from, looked up directly rather
            # than by matching display names - two roots can share one (see
            # VirtualFileSystemBase._unique_root_name).
            path_i = vfs_i.file_list[item_i.tree_node_ancestors[0].node_id].absolute_path
        files_e = []
        vfs_e = context.scene.albam.exported
        index_e = vfs_e.file_list_selected_index
        item_e = vfs_e.file_list[index_e]
        exported = [item for item in vfs_e.file_list
                    if item.is_expandable is False]
        for e in exported:
            try:
                parent = e.tree_node_ancestors[0].node_id
            except IndexError:
                continue
            if parent == item_e.name:
                files_e.append(e)

        # Rebuilding a container is the engine's own business - the formats
        # have nothing in common beyond both being archives - so it is looked
        # up rather than hardcoded here.
        extension = _extension_from_name(os.path.basename(path_i))
        writer = blender_registry.archive_writer_registry.get((item_i.app_id, extension))
        if writer is None:
            self.report({'ERROR'},
                        f"No way to repack a {extension!r} archive for {item_i.app_id}")
            return
        # Every export setting the panel offers is passed to whichever writer
        # was looked up; a writer takes the ones it understands and ignores
        # the rest, which is what the **options in its contract is for. An
        # app_id branch here would put one engine's option back in the UI.
        options = {
            "remove_unused_textures": context.scene.albam.export_settings.remove_unused_textures,
        }
        archive = writer(path_i, files_e, **options)
        # Everything is built before anything is written, so a failure in
        # either step (a pack not found, a numbering check) leaves no
        # half-written mod on disk.
        companion_writer = blender_registry.companion_archive_writer_registry.get(
            (item_i.app_id, extension))
        companions = companion_writer(path_i, files_e, **options) if companion_writer else {}

        # A companion's relative path is laid out from the parent of the
        # archive's own folder: that is where the game, and the importer,
        # look for what sits beside an archive's folder (RE4 UHD's texture
        # packs, BIO4/ImagePackHD/ beside BIO4/Em/). Saving into the install,
        # or into a mod folder that mirrors its layout, then just works, and
        # re-importing the saved archive finds what was written with it.
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(self.filepath)))
        companion_paths = {os.path.join(base_dir, relative_path): data
                           for relative_path, data in companions.items()}

        # Companions are files the user never picked in the file browser, so
        # saving into an install used to overwrite shipped texture packs with
        # no backup (#395). Before anything is written, every file about to
        # be replaced - the archive and its companions - is copied aside
        # once, keeping the first original. Engines without companions (all
        # but RE4 UHD) keep the behaviour they always had.
        backed_up = []
        if companion_writer is not None:
            for target in [self.filepath, *companion_paths]:
                backup = _backup_original(target)
                if backup:
                    backed_up.append(backup)

        with open(self.filepath, "wb") as f:
            f.write(archive)

        written = []
        for companion_path, data in companion_paths.items():
            os.makedirs(os.path.dirname(companion_path), exist_ok=True)
            with open(companion_path, "wb") as f:
                f.write(data)
            written.append(companion_path)
        if written:
            self.report({'INFO'}, f"Also wrote {', '.join(sorted(written))}")
        if backed_up:
            self.report({'INFO'}, f"Originals backed up as {', '.join(sorted(backed_up))}")

    @classmethod
    def poll(cls, context):
        vfs_e = context.scene.albam.exported
        vfs_i = context.scene.albam.vfs
        # TODO: simplify this mess
        if len(vfs_e.file_list) == 0 or len(vfs_i.file_list) == 0:
            return False
        index_e = vfs_e.file_list_selected_index
        index_i = vfs_i.file_list_selected_index
        if index_e < (len(vfs_e.file_list)):
            exported_item = vfs_e.file_list[index_e]
        else:
            return False
        if index_i < (len(vfs_i.file_list)):
            imported_item = vfs_i.file_list[index_i]
        else:
            return False
        if not exported_item or not imported_item:
            return False
        return imported_item.is_archive and exported_item.is_root


@blender_registry.register_blender_type
class ALBAM_OT_Patch(bpy.types.Operator):
    """Update an existing archive with selected resources"""
    FILEPATH = bpy.props.StringProperty(
        name="File Path",
        description="Filepath used for exporting the file",
        maxlen=1024,
        subtype='FILE_PATH',
    )

    bl_idname = "albam.patch"
    bl_label = "Update arc"
    filepath: FILEPATH

    def invoke(self, context, event):  # pragma: no cover
        self.filepath = ""
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            self._execute(context)
        except Exception:
            handle_operator_exception(self, "Patch failed")
            return {"CANCELLED"}
        return {"FINISHED"}

    def _execute(self, context):
        # FIXME don't import function here, use method in archive type
        # necessary for kaitaistruct unavailable when registering
        # blender types
        from ..engines.mtfw.archive import update_arc
        from ..engines.mtfw.arc_fs import AmbiguousExtension, UnknownExtension
        from ..lib.xcompress_encode import FrameTooLarge
        files_e = []
        vfs_e = context.scene.albam.exported
        index_e = vfs_e.file_list_selected_index
        item_e = vfs_e.file_list[index_e]
        exported = [
            item for item in vfs_e.file_list if item.is_expandable is False]
        for e in exported:
            try:
                parent = e.tree_node_ancestors[0].node_id
            except IndexError:
                continue
            if parent == item_e.name:
                files_e.append(e)
        remove_unused_textures = context.scene.albam.export_settings.remove_unused_textures
        try:
            arc = update_arc(self.filepath, files_e, remove_unused_textures=remove_unused_textures)
        except (AmbiguousExtension, UnknownExtension, FrameTooLarge) as err:
            # Something about the files given, not a bug: say what, rather
            # than offer a crash report.
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        with open(self.filepath, "wb") as f:
            f.write(arc)
        return {'FINISHED'}

    @classmethod
    def poll(cls, context):
        vfs = context.scene.albam.exported
        current_item = vfs.selected_vfile
        return current_item and current_item.is_root


@blender_registry.register_blender_type
class ALBAM_OT_FindReplace(ALBAM_OT_VirtualFileSystemSaveFileBase, bpy.types.Operator):
    bl_idname = "albam.find_and_replace"
    bl_description = "Find and replace exported resource in the archive"
    bl_label = "Find and Replace"
    VFS_ID = "exported"

    file_name: bpy.props.StringProperty()

    def draw(self, context):
        export_settings = context.scene.albam.export_settings
        row = self.layout
        row.prop(self, "file_name", text="",)
        row.prop(export_settings, "far_add_new", text="Add as a new file to the archive")

    def execute(self, context):
        export_settings = context.scene.albam.export_settings
        # launch file selector
        export_settings.far_file_name = self.file_name
        bpy.ops.wm.findreplace_file_sel('INVOKE_DEFAULT')
        return {'FINISHED'}

    def invoke(self, context, event):
        vfs = self.get_vfs(self, context)
        vfile = vfs.selected_vfile
        self.file_name = os.path.splitext(vfile.display_name)[0]
        return context.window_manager.invoke_props_dialog(self)


@blender_registry.register_blender_type
class ALBAM_OT_FindReplaceFileSel(ALBAM_OT_VirtualFileSystemSaveFileBase, bpy.types.Operator):
    bl_idname = "wm.findreplace_file_sel"
    bl_label = "Select arc"
    VFS_ID = "exported"
    FILEPATH = bpy.props.StringProperty(
        name="File Path",
        description="Filepath used for exporting the file",
        maxlen=1024,
        subtype='FILE_PATH',
    )

    filepath: FILEPATH
    filter_glob: bpy.props.StringProperty(default='*.arc', options={'HIDDEN'}, maxlen=255)  # noqa

    def execute(self, context):
        export_settings = context.scene.albam.export_settings
        file_name = export_settings.far_file_name
        add_new = export_settings.far_add_new
        vfs = self.get_vfs(self, context)
        vfile = vfs.selected_vfile
        from ..engines.mtfw.archive import find_and_replace_in_arc
        from ..engines.mtfw.arc_fs import AmbiguousExtension, UnknownExtension
        from ..lib.xcompress_encode import FrameTooLarge
        try:
            arc = find_and_replace_in_arc(self.filepath, vfile, file_name, add_new)
        except (AmbiguousExtension, UnknownExtension, FrameTooLarge) as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        if arc:
            with open(self.filepath, "wb") as f:
                f.write(arc)
        return {'FINISHED'}

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}


@blender_registry.register_blender_type
class ALBAM_OT_VirtualFileSystemRemoveRootVFileExported(
        ALBAM_OT_VirtualFileSystemRemoveRootVFileBase, bpy.types.Operator):
    """Remove exported resources"""
    bl_idname = "albam.remove_exported"
    bl_label = "Remove exported files"
    bl_description = "Remove exported files"
    VFS_ID = "exported"
