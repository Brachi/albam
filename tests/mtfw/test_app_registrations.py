"""Every app albam can import a .mod from must be mountable in the file tree.

DMC4SE shipped without its fs_root_loader registrations, so "Add Files" on the
game folder fell back to a plain directory listing: the import panel showed the
.arc files as ordinary files and none of their contents, and no model could be
reached from the tree even though importing by path worked.
"""
import pytest

from albam.apps import APPS
from albam.registry import blender_registry


def _mod_apps():
    return [app[0] for app in APPS
            if (app[0], "mod") in blender_registry.import_registry]


@pytest.mark.parametrize("app_id", _mod_apps())
def test_a_game_folder_can_be_mounted(app_id):
    assert (app_id, None) in blender_registry.fs_root_loader_registry, (
        f"{app_id} has a .mod importer but no folder loader: mounting the game "
        f"folder would list its archives instead of their contents")


@pytest.mark.parametrize("app_id", _mod_apps())
def test_an_archive_can_be_mounted(app_id):
    assert (app_id, "arc") in blender_registry.fs_root_loader_registry, (
        f"{app_id} has a .mod importer but no .arc loader")
