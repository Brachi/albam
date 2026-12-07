"""Weapon models (Em/wepNN.udas): Import whole character opens them, and
Export Character ARC packages an edit of one. Needs --game-dir."""
import os

import pytest

from tests.skip_policy import skip_missing
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

from albam.engines.cie import chararc


@pytest.fixture
def game(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists("Em/wep38.udas"):
        skip_missing("Em/wep38.udas is not in this install")
    return game


def test_an_edited_weapon_becomes_a_package(game, tmp_path, _clean_scene):  # noqa: F811
    """Ada's Punisher (wep38): Import whole character, move the gun a hair,
    Export Character ARC - the package bakes onto the game's weapon."""
    import bpy
    from albam.engines.cie import assembly
    for col in list(bpy.data.collections):
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            bpy.data.collections.remove(col)
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    root = vfs.add_real_file("re4uhd", os.path.join(game.bio4, "Em", "wep38.udas.lfs")).name
    vfs.file_list_selected_index = vfs.file_list.find(root)
    assert bpy.ops.albam.import_character(simple=False) == {"FINISHED"}
    col = next(c for c in bpy.data.collections if c.get(assembly.ASSEMBLY_PROPERTY) == "wep38.udas.lfs")
    part = next(a for a in assembly.assembly_assets(col) if assembly.asset_meshes(a))
    for mesh in assembly.asset_meshes(part):
        for v in mesh.data.vertices:
            v.co.z += 0.002
    vfs.file_list_selected_index = vfs.file_list.find(root)
    out = tmp_path / "Punisher.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    baked = chararc.bake([chararc.read_arc(out.read_bytes())], game).outputs
    assert "Em/wep38.udas" in baked
    assert baked["Em/wep38.udas"] != game.payload("Em/wep38.udas")
