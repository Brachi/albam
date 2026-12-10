import bpy

from ..apps import APPS, REENGINE_APPS
from .error_handling import handle_operator_exception
from ..registry import blender_registry
from ..vfs import ALBAM_OT_VirtualFileSystemCollapseToggle, VirtualFile
from ..data_loading import AppsUserDataConfigManager

# REENGINE_APPS[0] is a stray None (pre-existing, unrelated) - filtered out
# before unpacking, not after (unpacking None itself raises TypeError).
REENGINE_APP_IDS = {entry[0] for entry in REENGINE_APPS if entry}


def get_app_dir_from_config(self, context):
    current_app = context.scene.albam.apps.app_selected
    current_app_userdata = AppsUserDataConfigManager().get_app_section(current_app)
    if current_app_userdata:
        context.scene.albam.apps.app_dir = current_app_userdata.get("app_dir", "")
        context.scene.albam.apps.path_list_file = current_app_userdata.get("path_list_file", "")
    else:
        context.scene.albam.apps.app_dir = ""
        context.scene.albam.apps.path_list_file = ""


def set_app_dir_config(self, context):
    current_app = context.scene.albam.apps.app_selected
    current_dir = context.scene.albam.apps.app_dir
    if not current_dir:
        return

    config_mgr = AppsUserDataConfigManager()
    app_section = config_mgr.get_app_section(current_app)
    if not app_section:
        config_mgr.config.add_section(current_app)
        app_section = config_mgr.get_app_section(current_app)
    app_section["app_dir"] = current_dir

    config_mgr.save()


def set_path_list_file_config(self, context):
    current_app = context.scene.albam.apps.app_selected
    current_path = context.scene.albam.apps.path_list_file
    if not current_path:
        return

    config_mgr = AppsUserDataConfigManager()
    app_section = config_mgr.get_app_section(current_app)
    if not app_section:
        config_mgr.config.add_section(current_app)
        app_section = config_mgr.get_app_section(current_app)
    app_section["path_list_file"] = current_path

    config_mgr.save()


def report_missing_textures(operator):
    """Surface textures the importer couldn't find in any loaded arc (see
    albam/engines/mtfw/texture.py) as a UI warning on `operator`. A console
    print alone is easy to miss, and users chase the shader or the export
    instead of just loading the right arc.

    Shared between ALBAM_OT_Import and ALBAM_OT_BatchImportFolder - both
    end up importing .mod files through ALBAM_OT_Import._execute(), so both
    can have missing textures to report.
    """
    from ..engines.mtfw.texture import build_missing_textures_report, get_missing_textures
    message = build_missing_textures_report(get_missing_textures())
    if message:
        operator.report({'WARNING'}, message)


def folder_descendants(vfs, folder_item):
    """Every non-folder vfile under `folder_item`, scoped to the root
    `folder_item` itself belongs to.

    A node id is `app_id::<path parts>` with no root in it (see
    albam.vfs.Tree), so two archives mounted under the same name - and
    therefore holding the same internal paths - give their identically
    placed folders the *same* node id, and give the files under either one
    an ancestor list naming that shared id. Matching on the ancestor id
    alone then batch-imports both archives' copies when the user picked one
    archive's folder in the file tree (#275). `tree_node.root_id` is unique
    per root (VirtualFileSystemBase._unique_root_name), so it is what tells
    the two apart; a root node carries its own id in `name` instead, with
    `tree_node.root_id` left empty.
    """
    root_id = folder_item.name if folder_item.is_root else folder_item.tree_node.root_id
    folder_node_id = folder_item.name
    for item in vfs.file_list:
        if item.is_expandable or item.is_root:
            continue
        if item.tree_node.root_id != root_id:
            continue
        if any(anc.node_id == folder_node_id for anc in item.tree_node_ancestors):
            yield item


@blender_registry.register_blender_prop_albam(name="apps")
class AlbamApps(bpy.types.PropertyGroup):
    app_selected : bpy.props.EnumProperty(name="", items=APPS, update=get_app_dir_from_config)
    app_dir : bpy.props.StringProperty(name="", description="", update=set_app_dir_config)
    # RE Engine only (see REENGINE_APP_IDS): a .pak's file entries carry only
    # hashes, not paths, so reng needs an external plaintext candidate-path
    # list to resolve anything at all (see albam.engines.reng.pak_fs).
    path_list_file : bpy.props.StringProperty(name="", description="", update=set_path_list_file_config)
    mouse_x: bpy.props.IntProperty()
    mouse_y: bpy.props.IntProperty()


@blender_registry.register_blender_prop_albam(name="import_settings")
class AlbamImportSettings(bpy.types.PropertyGroup):
    import_only_main_lods: bpy.props.BoolProperty(default=True)
    batch_import_folder: bpy.props.BoolProperty(default=False)
    use_collections: bpy.props.BoolProperty(
        default=False,
        description="Create collections for imported objects and group meshes by nonzero Group ID",
    )


def _mesh_group_id(bl_object, app_id):
    if bl_object.type != "MESH":
        return 0
    try:
        custom_properties = bl_object.data.albam_custom_properties.get_custom_properties_for_appid(app_id)
    except (AttributeError, KeyError):
        return 0
    return getattr(custom_properties, "idx_group", 0)


def _move_imported_objects_to_collections(context, bl_container, app_id):
    """Put an imported object hierarchy in a base collection.

    Meshes with nonzero Group IDs are placed in child collections. Objects
    without a Group ID stay directly in the base. Containers that aren't
    objects (a texture import returns an Image) are left where they are.
    """
    if not isinstance(bl_container, bpy.types.Object):
        return
    base_collection = bpy.data.collections.new(bl_container.name)
    context.scene.collection.children.link(base_collection)
    group_collections = {}
    imported_objects = (bl_container, *bl_container.children_recursive)

    for bl_object in imported_objects:
        group_id = _mesh_group_id(bl_object, app_id)
        target_collection = base_collection
        if group_id:
            target_collection = group_collections.get(group_id)
            if target_collection is None:
                target_collection = bpy.data.collections.new(f"Group ID {group_id}")
                base_collection.children.link(target_collection)
                group_collections[group_id] = target_collection

        for old_collection in tuple(bl_object.users_collection):
            old_collection.objects.unlink(bl_object)
        target_collection.objects.link(bl_object)


@blender_registry.register_blender_type
class ALBAM_OT_Import(bpy.types.Operator):
    """Import item from virtual file system"""
    bl_idname = "albam.import_vfile"
    bl_label = "import item"

    def execute(self, context):  # pragma: no cover
        from ..engines.mtfw.texture import reset_missing_textures
        # Reset once here, not per-file: a batch import of a whole folder is
        # still one import operation from the user's point of view, and
        # should get one summary at the end, not one per .mod.
        reset_missing_textures()

        batch = context.scene.albam.import_settings.batch_import_folder
        vfile = self.get_selected_item(context)

        if batch and vfile and vfile.is_expandable:
            return self._execute_batch(vfile, context)

        try:
            bl_object = self._execute(vfile, context)
            # Animations right now don't return a blender object
            if bl_object:
                bl_object.albam_asset.original_bytes = vfile.get_bytes()
                bl_object.albam_asset.app_id = vfile.app_id
                bl_object.albam_asset.relative_path = vfile.relative_path
                bl_object.albam_asset.extension = vfile.extension
                self._set_asset_type(vfile, bl_object)
                self._make_exportable(vfile, bl_object, context)

        except Exception:
            handle_operator_exception(self, "Import failed")
            report_missing_textures(self)
            return {"CANCELLED"}
        self.report({'INFO'}, 'Import successful')
        report_missing_textures(self)
        return {"FINISHED"}

    def _execute_batch(self, folder_item, context):
        vfs = context.scene.albam.vfs
        imported_count = 0
        failed = []

        for item in folder_descendants(vfs, folder_item):
            if not item.display_name.lower().endswith(".mod"):
                continue
            if (item.app_id, item.extension) not in blender_registry.importable_extensions:
                continue
            try:
                bl_object = self._execute(item, context)
                if bl_object:
                    bl_object.albam_asset.original_bytes = item.get_bytes()
                    bl_object.albam_asset.app_id = item.app_id
                    bl_object.albam_asset.relative_path = item.relative_path
                    bl_object.albam_asset.extension = item.extension
                    self._set_asset_type(item, bl_object)
                    self._make_exportable(item, bl_object, context)
                    imported_count += 1
            except Exception:
                failed.append(item.display_name)

        msg = f"Batch imported {imported_count} .mod file(s)"
        if failed:
            msg += f", {len(failed)} failed: {', '.join(failed)}"
        self.report({'INFO'}, msg)
        report_missing_textures(self)
        return {"FINISHED"}

    def _make_exportable(self, vfile, bl_object, context):
        export_function = blender_registry.export_registry.get((vfile.app_id, vfile.extension))
        if export_function:
            exportable = context.scene.albam.exportable.file_list.add()
            exportable.bl_object = bl_object
            context.scene.albam.exportable.file_list.update()

    def _set_asset_type(self, vfile, bl_object):
        app_id = vfile.app_id
        ext = vfile.extension
        # mandatory on register decorator
        asset_type = blender_registry.albam_asset_types.get((app_id, ext), "")
        bl_object.albam_asset.asset_type = asset_type

    @staticmethod
    def _execute(vfile: VirtualFile, context: bpy.types.Context):
        bl_container = None
        import_function = blender_registry.import_registry[(vfile.app_id, vfile.extension)]

        bl_container = import_function(vfile, context)
        if not bl_container:
            return

        if bl_container.type != "ARMATURE" and bl_container.type != "IMAGE":
            try:
                # An import function may have linked it already - armature
                # building needs that, and an engine whose container is not
                # an armature can have the same reason. Linking twice raises,
                # and it means the object is where it needs to be, which is
                # the same reason the children below are guarded.
                bpy.context.collection.objects.link(bl_container)
            except RuntimeError:
                pass
        for child in getattr(bl_container, "children_recursive", {}):
            try:
                # already linked
                bpy.context.collection.objects.link(child)
            except RuntimeError:
                pass

        if context.scene.albam.import_settings.use_collections:
            _move_imported_objects_to_collections(context, bl_container, vfile.app_id)
        return bl_container

    @classmethod
    def poll(cls, context):
        item = cls.get_selected_item(context)
        if not item:
            return False
        batch = context.scene.albam.import_settings.batch_import_folder
        if batch and item.is_expandable:
            return True
        if (item.app_id, item.extension) not in blender_registry.importable_extensions:
            return False
        custom_poll_func = blender_registry.import_operator_poll_funcs.get(item.extension)
        if custom_poll_func:
            return custom_poll_func(cls, context)
        return True

    @staticmethod
    def get_selected_item(context):
        # TODO: delete
        if len(context.scene.albam.vfs.file_list) == 0:
            return None
        index = context.scene.albam.vfs.file_list_selected_index
        try:
            item = context.scene.albam.vfs.file_list[index]
        except IndexError:
            # list might have been cleared
            return
        return item


class ALBAM_UL_VirtualFileSystemUIBase:
    EXPAND_ICONS = {
        False: "TRIA_RIGHT",
        True: "TRIA_DOWN",
    }
    collapse_toggle_operator_cls = None

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        for _ in range(item.tree_node.depth):
            layout.split(factor=0.01)

        if item.is_expandable:
            icon = self.EXPAND_ICONS[item.is_expanded]
        elif item.albam_asset_type == "MODEL":
            icon = "OUTLINER_OB_MESH"
        elif item.albam_asset_type == "ANIMATION":
            icon = "ACTION"
        elif item.albam_asset_type == "MATERIAL":
            icon = "MATERIAL"
        elif item.albam_asset_type == "TEXTURE":
            icon = "TEXTURE"
        else:
            icon = "DOT"
        col = layout.column()
        col.enabled = item.is_expandable
        op = col.operator(self.collapse_toggle_operator_cls.bl_idname, text="", icon=icon)
        op.button_index = index

        layout.column().label(text=item.display_name)

    def filter_items(self, context, data, propname):
        filtered_items = []
        # After pressing expand toggle "node_name: is_expanded" item is added to the cache
        cache = self.collapse_toggle_operator_cls.NODES_CACHE
        item_list = getattr(data, propname)

        root_nodes = [item for item in item_list if item.is_root]
        # Invalidate cache, it stores during the session even if blend file was changed
        if cache:
            if len(root_nodes) == 0:
                cache.clear()
            else:
                for root_node in root_nodes:
                    if root_node.name not in cache.keys() or len(root_nodes) != len(cache.keys()):
                        cache.clear()
        # The addon doesn't save a cache of toggle buttons states so it needs to rebuild
        if not cache and len(item_list) > 0:
            for root_node in root_nodes:
                child_nodes = [item for item in item_list if item.tree_node.root_id == root_node.name]
                child_nodes.append(root_node)
                cache[root_node.name] = {
                    item.name: item.is_expanded for item in child_nodes if item.is_expandable}

        for item in item_list:
            if item.is_archive or item.is_root:
                filtered_items.append(self.bitflag_filter_item)

            elif all(cache[item.tree_node.root_id].get(anc.node_id, False)
                     for anc in item.tree_node_ancestors):
                filtered_items.append(self.bitflag_filter_item)

            else:
                filtered_items.append(0)

        return filtered_items, []


@blender_registry.register_blender_type
class ALBAM_UL_VirtualFileSystemUI(ALBAM_UL_VirtualFileSystemUIBase, bpy.types.UIList):
    collapse_toggle_operator_cls = ALBAM_OT_VirtualFileSystemCollapseToggle


@blender_registry.register_blender_type
class ALBAM_PT_ImportSection(bpy.types.Panel):
    bl_category = "Albam [Beta]"
    bl_idname = "ALBAM_PT_ImportSection"
    bl_label = "Import"
    bl_region_type = "UI"
    bl_space_type = "VIEW_3D"

    def draw(self, context):
        row = self.layout.row()
        row.operator("albam.app_config_popup", icon="OPTIONS")
        row.prop(context.scene.albam.apps, "app_selected")


@blender_registry.register_blender_type
class ALBAM_PT_FileExplorer(bpy.types.Panel):
    bl_category = "Albam [Beta]"
    bl_idname = "ALBAM_PT_FileExplorer"
    bl_label = "File Explorer"
    bl_options = {"HIDE_HEADER"}
    bl_parent_id = "ALBAM_PT_ImportSection"
    bl_region_type = "UI"
    bl_space_type = "VIEW_3D"

    def draw(self, context):
        self.layout.separator()
        self.layout.separator()
        split = self.layout.split(factor=0.1)
        col = split.column()
        col.operator("albam.add_files", icon="FILE_NEW", text="")
        col.operator("albam.add_folder", icon="NEWFOLDER", text="")
        col.operator("albam.save_file", icon="SORT_ASC", text="")
        col.operator("albam.remove_imported", icon="X", text="")
        col = split.column()
        col.template_list(
            "ALBAM_UL_VirtualFileSystemUI",
            "",
            context.scene.albam.vfs,
            "file_list",
            context.scene.albam.vfs,
            "file_list_selected_index",
            sort_lock=True,
            rows=8,
        )
        self.layout.row()
        self.layout.row()


@blender_registry.register_blender_type
class ALBAM_PT_ImportOptionsCustom(bpy.types.Panel):
    # TODO: better class name
    bl_category = "Albam [Beta]"
    bl_idname = "ALBAM_PT_ImportOptionsCustom"
    bl_label = ""
    bl_parent_id = "ALBAM_PT_ImportSection"
    bl_region_type = "UI"
    bl_space_type = "VIEW_3D"

    def draw(self, context):
        current_item = ALBAM_OT_Import.get_selected_item(context)
        if not current_item:
            return
        ext = current_item.extension
        draw_func = blender_registry.import_options_custom_draw_funcs.get(ext)
        if not draw_func:
            return
        draw_func(self, context)

    @classmethod
    def poll(self, context):
        current_item = ALBAM_OT_Import.get_selected_item(context)
        if not current_item:
            return False
        ext = current_item.extension
        poll_func = blender_registry.import_options_custom_poll_funcs.get(ext)
        if not poll_func:
            return False
        return poll_func(self, context)


@blender_registry.register_blender_type
class ALBAM_OT_AppConfigPopup(bpy.types.Operator):
    """App settings"""
    bl_label = ""
    bl_idname = "albam.app_config_popup"

    # TODO: warning icon if required settings not present

    def invoke(self, context, event):
        x = context.scene.albam.apps.mouse_x
        y = context.scene.albam.apps.mouse_y
        if x and y:
            context.window.cursor_warp(x, y)
        else:
            context.scene.albam.apps.mouse_x = event.mouse_x
            context.scene.albam.apps.mouse_y = event.mouse_y
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        context.scene.albam.apps.mouse_x = 0
        context.scene.albam.apps.mouse_y = 0
        return {'FINISHED'}

    def draw(self, context):
        layout = self.layout

        apps = context.scene.albam.apps
        current_app = context.scene.albam.apps.app_selected
        current_app_name = apps.bl_rna.properties["app_selected"].enum_items[current_app].name
        layout.label(text=f"{current_app_name}")
        layout.row()

        row = self.layout.row(heading="App Folder:", align=True)
        row.prop(context.scene.albam.apps, "app_dir")
        row.operator("albam.app_dir_setter", text="", icon="FILEBROWSER")

        if current_app in REENGINE_APP_IDS:
            row = self.layout.row(heading="Path List:", align=True)
            row.prop(context.scene.albam.apps, "path_list_file")
            row.operator("albam.path_list_file_setter", text="", icon="FILEBROWSER")


@blender_registry.register_blender_type
class ALBAM_OT_AppDirSetter(bpy.types.Operator):
    bl_idname = "albam.app_dir_setter"
    bl_label = "Select App Folder"

    DIRECTORY = bpy.props.StringProperty(subtype="DIR_PATH")
    directory: DIRECTORY

    def invoke(self, context, event):
        wm = context.window_manager
        wm.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        context.scene.albam.apps.app_dir = self.directory
        bpy.ops.albam.app_config_popup("INVOKE_DEFAULT")
        return {"FINISHED"}

    def cancel(self, context):
        bpy.ops.albam.app_config_popup("INVOKE_DEFAULT")


@blender_registry.register_blender_type
class ALBAM_OT_PathListFileSetter(bpy.types.Operator):
    bl_idname = "albam.path_list_file_setter"
    bl_label = "Select Path List"

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")  # noqa: F821

    def invoke(self, context, event):
        wm = context.window_manager
        wm.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        context.scene.albam.apps.path_list_file = self.filepath
        bpy.ops.albam.app_config_popup("INVOKE_DEFAULT")
        return {"FINISHED"}

    def cancel(self, context):
        bpy.ops.albam.app_config_popup("INVOKE_DEFAULT")


@blender_registry.register_blender_type
class ALBAM_PT_ImportButton(bpy.types.Panel):
    bl_category = "Albam [Beta]"
    bl_idname = "ALBAM_PT_ImportButton"
    bl_label = "Import (unused)"
    bl_options = {"HIDE_HEADER"}
    bl_parent_id = "ALBAM_PT_ImportSection"
    bl_region_type = "UI"
    bl_space_type = "VIEW_3D"

    def draw(self, context):
        self.layout.separator()
        row = self.layout.row()
        row.operator("wm.import_options", icon="OPTIONS", text="")
        row.operator("albam.import_vfile", text="Import")
        if context.scene.albam.apps.app_selected == "re4uhd":
            # RE4 UHD only: the whole character as Head / Hair / Body / Hands
            # objects, rather than one game part at a time.
            big = self.layout.row()
            big.scale_y = 1.6
            big.operator("albam.import_character",
                         text="Import whole character (Head / Hair / Body / Hands)",
                         icon="ARMATURE_DATA")
        self.layout.row()


@blender_registry.register_blender_type
class ALBAM_WM_OT_ImportOptions(bpy.types.Operator):
    """Set settings for importing"""
    bl_label = "Import Options"
    bl_idname = "wm.import_options"

    def execute(self, context):
        return {'FINISHED'}

    def draw(self, context):
        import_settings = context.scene.albam.import_settings
        layout = self.layout
        layout.prop(import_settings, "import_only_main_lods", text="Import main LODs only")
        layout.prop(import_settings, "batch_import_folder", text="Batch import folder (.mod)")
        layout.prop(import_settings, "use_collections", text="Move to Blender collections")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)


@blender_registry.register_blender_type
class ALBAM_OT_BatchImportFolder(bpy.types.Operator):
    """Import all .mod files from the selected folder in the VFS tree"""
    bl_idname = "albam.batch_import_folder"
    bl_label = "Batch import folder"

    def execute(self, context):
        from ..engines.mtfw.texture import reset_missing_textures
        # Same reasoning as ALBAM_OT_Import.execute(): one summary for the
        # whole folder, not one per .mod.
        reset_missing_textures()

        vfs = context.scene.albam.vfs
        if len(vfs.file_list) == 0:
            self.report({'WARNING'}, 'No files loaded')
            return {'CANCELLED'}

        index = vfs.file_list_selected_index
        selected = vfs.file_list[index]

        if not selected.is_expandable:
            self.report({'WARNING'}, 'Select a folder, not a file')
            return {'CANCELLED'}

        # Find all .mod children of the selected folder
        mod_items = [item for item in folder_descendants(vfs, selected)
                     if item.display_name.lower().endswith(".mod")]

        if not mod_items:
            self.report({'WARNING'}, 'No .mod files found in selected folder')
            return {'CANCELLED'}

        imported_count = 0
        failed = []
        for vfile in mod_items:
            if (vfile.app_id, vfile.extension) not in blender_registry.importable_extensions:
                continue
            try:
                bl_object = ALBAM_OT_Import._execute(vfile, context)
                if bl_object:
                    bl_object.albam_asset.original_bytes = vfile.get_bytes()
                    bl_object.albam_asset.app_id = vfile.app_id
                    bl_object.albam_asset.relative_path = vfile.relative_path
                    bl_object.albam_asset.extension = vfile.extension
                    asset_type = blender_registry.albam_asset_types.get(
                        (vfile.app_id, vfile.extension), "")
                    bl_object.albam_asset.asset_type = asset_type
                    export_function = blender_registry.export_registry.get(
                        (vfile.app_id, vfile.extension))
                    if export_function:
                        exportable = context.scene.albam.exportable.file_list.add()
                        exportable.bl_object = bl_object
                        context.scene.albam.exportable.file_list.update()
                    imported_count += 1
            except Exception:
                failed.append(vfile.display_name)

        msg = f"Imported {imported_count} .mod file(s)"
        if failed:
            msg += f", {len(failed)} failed: {', '.join(failed)}"
        self.report({'INFO'}, msg)
        report_missing_textures(self)
        return {'FINISHED'}

    @classmethod
    def poll(cls, context):
        if len(context.scene.albam.vfs.file_list) == 0:
            return False
        index = context.scene.albam.vfs.file_list_selected_index
        try:
            item = context.scene.albam.vfs.file_list[index]
        except IndexError:
            return False
        return item.is_expandable
