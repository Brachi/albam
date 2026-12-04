"""Ada's cutscene models: Import whole character of her gameplay model opens
the cutscene model of that outfit, and one Export Character ARC writes its
cutscenes and the gameplay model (the red dress: r*.evd + pl02; the spy
outfit: s*.evd and two island scenes calling the body pl0c0a + pl0c).
Needs --game-dir (re4uhd)."""
import os

import bpy
import pytest

from tests.skip_policy import skip_missing
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401

from albam.engines.cie import assembly, chararc

BODY = "em/pl02/pl020a.bin"
FACE = "event/model/ev0200/ev0201.bin"
DRESS_SCENES = ["r105s10", "r20bs00", "r22as00", "r300s00", "r30as00", "r317s05", "r325s00", "r329s00",
                "r332s00", "r332s10", "r332s20"]


@pytest.fixture
def bio4(pytestconfig):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    bio4 = os.path.join(dirs["re4uhd"], "BIO4")
    if not chararc.GameFiles(bio4).exists("Evd/s332s20.evd"):
        skip_missing("Ada's cutscenes are not in this install")
    return bio4


def _import_whole(bio4, rel):
    """Import whole character with the gameplay model selected, as the user does."""
    for col in list(bpy.data.collections):
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            bpy.data.collections.remove(col)
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = "re4uhd"
    root = vfs.add_real_file("re4uhd", os.path.join(bio4, *rel.split("/")) + ".lfs")
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    assert bpy.ops.albam.import_character() == {"FINISHED"}
    return next(c for c in bpy.data.collections if c.get(assembly.ASSEMBLY_PROPERTY))


def _parts(col):
    return sorted(a.albam_asset.relative_path.replace("\\", "/").lstrip("/")
                  for a in assembly.assembly_assets(col))


def _nudge(col, name):
    asset = next(a for a in assembly.assembly_assets(col) if a.albam_asset.relative_path.endswith(name))
    for m in assembly.asset_meshes(asset):
        for v in m.data.vertices:
            v.co.z += 0.002


def _export(col, stem, tmp_path):
    vfs = bpy.context.scene.albam.vfs
    vfs.file_list_selected_index = next(i for i, vf in enumerate(vfs.file_list)
                                        if vf.is_root and vf.display_name.startswith(stem))
    out = tmp_path / "Ada.arc"
    assert bpy.ops.albam.export_character_arc(filepath=str(out), mod_name="t", make_fmm=False) == {"FINISHED"}
    return chararc.read_arc(out.read_bytes())


def test_the_dress_opens_its_cutscene_model_with_only_ada_s_parts(bio4, _clean_scene):  # noqa: F811
    col = _import_whole(bio4, "Em/pl02.udas")
    assert col.get(assembly.CHARACTER_PROPERTY) == "ada"
    assert _parts(col) == sorted([BODY, "em/pl02/pl020e.bin", FACE, "event/model/ev0200/ev0202.bin",
                                  "event/model/ev0200/ev0203.bin", "event/model/ev0200/pl020g.bin"])


def test_a_dress_edit_reaches_every_dress_cutscene_and_pl02(bio4, _clean_scene, tmp_path):  # noqa: F811
    col = _import_whole(bio4, "Em/pl02.udas")
    _nudge(col, "pl020a.bin")
    _nudge(col, "ev0201.bin")
    arc = _export(col, "r332s20", tmp_path)
    targets = {b.target for b in arc.bindings}
    assert {f"evd:Evd/{s}.evd#{BODY}" for s in DRESS_SCENES} <= targets
    assert not any(t.startswith("evd:Evd/s") for t in targets)
    assert {"udas:Em/pl02.udas#000", "udas:Em/pl02.udas#002"} <= targets


def test_a_spy_edit_reaches_the_island_scenes_under_their_name_and_pl0c(
        bio4, _clean_scene, tmp_path):  # noqa: F811
    from albam.engines.cie.tpl_io import read_tpl
    col = _import_whole(bio4, "Em/pl0c.udas")
    _nudge(col, "pl020a.bin")
    arc = _export(col, "s332s20", tmp_path)
    targets = {b.target for b in arc.bindings}
    assert {f"evd:Evd/s{s[1:]}.evd#{BODY}" for s in DRESS_SCENES} <= targets
    assert {"evd:Evd/r405s00.evd#event/model/ev0c00/pl0c0a.bin",
            "evd:Evd/r40es00.evd#event/model/ev0c00/pl0c0a.bin"} <= targets
    assert not any(t.startswith("evd:Evd/r3") for t in targets)
    assert "udas:Em/pl0c.udas#000" in targets
    blobs = [arc.blobs[b.blob] for b in arc.bindings if b.target.startswith("udas:Em/pl0c.udas")]
    packs = {s.pack_id for d in blobs if chararc._is_tpl(d) for s in read_tpl(d)[1]}
    assert packs <= {0x0100000C}


def _reach(bin_bytes):
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    parsed = Re4UhdBin.from_bytes(bin_bytes)
    parsed._read()
    return max(abs(v.x) for v in parsed.vertex_positions)


def test_the_spy_body_s_fingers_stay_out_of_pl0c_s_body(bio4, _clean_scene):  # noqa: F811
    """The cutscene fingers (bones 34-63) are weighted by no gameplay part:
    folded up to the forearm they made a second, open hand on Assignment
    Ada's body - gameplay draws her hands in the hand parts (bones 10/16)."""
    from albam.engines.cie.chararc_ui import gameplay_exports
    col = _import_whole(bio4, "Em/pl0c.udas")
    _nudge(col, "pl020a.bin")
    game = chararc.GameFiles(bio4)
    target = chararc.catalog_lookup("Evd/s332s20.evd", char_id="ada")[1]
    _rel, exported, _warnings = gameplay_exports(bpy.context, col, target, game)
    original = chararc.udas_entries(game.payload("Em/pl0c.udas"))[0][1]
    assert _reach(dict(exported)["pl0c_000.bin"]) <= _reach(original) + 10
