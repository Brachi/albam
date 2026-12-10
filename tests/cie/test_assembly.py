"""Whole-character workflow (albam.engines.cie.assembly) and the Fluffy Mod
Manager output (chararc.write_fmm_mod).

The grouping and FMM tests need no game data; the import tests use the
install through --game-dir and the hashed archive dataset.
"""
import json
import os
from types import SimpleNamespace

import bpy
import pytest

from tests.skip_policy import skip_missing

from albam.engines.cie import assembly, chararc, replace
from tests.cie.lfs_paths import resolve_archive_hashes
from tests.cie.test_chararc import _build_udas, _tpl, PACK_ID
from tests.cie.test_pack_operator import _clean_scene  # noqa: F401
from tests.cie.test_pack_writer import FAKE_DDS, FAKE_TGA, _build_pack
from albam.engines.cie.tpl_io import read_tpl

DATASETS_DIR = os.path.join(os.path.dirname(__file__), "datasets")
with open(os.path.join(DATASETS_DIR, "bin_serialization_hashes.json")) as f:
    DATASET = json.load(f)

LEON_LIKE = [  # (entry, bone ids) as measured on Leon's pl00
    ("p_000", list(range(119))),
    ("p_002", [2, 3, 4] + list(range(26, 56))),
    ("p_004", [0, 1, 2, 3, 4] + list(range(26, 56))),
    ("p_014", [9, 10]), ("p_015", [9, 10]),
    ("p_016", [15, 16]), ("p_017", [15, 16]),
    ("p_008", [0]), ("p_108", [0, 1, 2, 3, 4, 5]),
    ("p_006", list(range(117))),
]


def pytest_generate_tests(metafunc):
    if "local_app_id" in metafunc.fixturenames and "local_archive_path_hash" in metafunc.fixturenames:
        metafunc.parametrize(("local_app_id", "local_archive_path_hash"),
                             [(d["app_id"], d["archive_path_hash"]) for d in DATASET],
                             ids=[f"{d['app_id']}-{d['archive_path_hash']}" for d in DATASET],
                             scope="session")


# ----------------------------------------------------------- grouping
def test_parts_are_grouped_like_an_mt_framework_character():
    plan = assembly.plan_parts([(SimpleNamespace(display_name=n), ids) for n, ids in LEON_LIKE])
    groups = {v.display_name: g for v, g, _ids, _alt in plan}
    assert groups["p_000"] == groups["p_006"] == "body"
    assert groups["p_002"] == groups["p_004"] == "head"
    assert {groups[n] for n in ("p_014", "p_015", "p_016", "p_017")} == {"hands"}
    assert groups["p_008"] == groups["p_108"] == "accessories"


def test_the_full_skeleton_is_imported_first_and_extra_hand_poses_are_alternates():
    plan = assembly.plan_parts([(SimpleNamespace(display_name=n), ids) for n, ids in LEON_LIKE])
    assert plan[0][0].display_name == "p_000"
    alternates = sorted(v.display_name for v, _g, _i, alt in plan if alt)
    assert alternates == ["p_015", "p_017"]


# ----------------------------------------------------------- Fluffy Mod Manager
@pytest.fixture
def game(tmp_path):
    bio4 = tmp_path / "BIO4"
    (bio4 / "Em").mkdir(parents=True)
    (bio4 / "ImagePackHD").mkdir()
    (bio4 / "Em" / "pl00.udas").write_bytes(_build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1))]))
    (bio4 / "ImagePackHD" / "01000000.pack.yz2").write_bytes(
        _build_pack(PACK_ID, [(FAKE_DDS, 1), (FAKE_TGA, 0)]))
    return chararc.GameFiles(str(bio4))


def test_a_fluffy_mod_mirrors_the_install_s_file_names(game, tmp_path):
    """A file the install ships loose is written loose; FMM overwrites by name."""
    outputs = {"Em/pl00.udas": b"new udas", "ImagePackHD/01000000.pack.yz2": b"new pack"}
    out = tmp_path / "mods" / "Leon mod"
    written = chararc.write_fmm_mod(outputs, game, {"name": "Leon mod", "version": "1.0",
                                                    "author": "me", "description": "two\nlines"},
                                    str(out))
    assert sorted(written) == ["BIO4/Em/pl00.udas", "BIO4/ImagePackHD/01000000.pack.yz2"]
    assert (out / "BIO4" / "Em" / "pl00.udas").read_bytes() == b"new udas"
    ini = (out / "modinfo.ini").read_text(encoding="utf-8")
    assert "name=Leon mod" in ini and "author=me" in ini and "description=two lines" in ini


def test_re_exporting_a_fluffy_mod_leaves_no_stale_game_files(game, tmp_path):
    out = tmp_path / "Leon mod"
    both = {"Em/pl00.udas": b"udas v1", "ImagePackHD/01000000.pack.yz2": b"pack v1"}
    chararc.write_fmm_mod(both, game, {"name": "Leon mod"}, str(out))
    (out / "readme.txt").write_text("mine")
    chararc.write_fmm_mod({"Em/pl00.udas": b"udas v2"}, game, {"name": "Leon mod"}, str(out))
    files = sorted(str(p.relative_to(out)).replace("\\", "/") for p in out.rglob("*") if p.is_file())
    assert files == ["BIO4/Em/pl00.udas", "modinfo.ini", "readme.txt"]
    assert (out / "BIO4" / "Em" / "pl00.udas").read_bytes() == b"udas v2"


def test_the_fluffy_mod_folder_sits_right_next_to_the_package(tmp_path):
    """Saving the .arc straight into Fluffy's Mods folder must give a mod
    Fluffy can install: modinfo.ini and BIO4/ one level below Mods. A wrapper
    folder made Fluffy install to <game root>/<mod name>/BIO4, ignored by the game."""
    mods = tmp_path / "Games" / "RE4" / "Mods"
    assert chararc.fmm_mod_dir(str(mods / "Leon.arc"), "gas mask") == str(mods / "gas mask")
    assert chararc.fmm_mod_dir(str(mods / "Leon.arc"), 'a:b?') == str(mods / "a_b_")
    assert chararc.fmm_mod_dir(str(mods / "Leon.arc"), "") == str(mods / "Leon mod")
    assert chararc.fmm_mod_dir(str(mods / "Leon.arc"), "Leon.arc") == str(mods / "Leon mod")


def test_a_fluffy_mod_never_overwrites_a_folder_that_is_not_one(game, tmp_path):
    out = tmp_path / "Leon mod"
    (out / "BIO4").mkdir(parents=True)
    (out / "keep.txt").write_text("not a mod")
    with pytest.raises(chararc.ArcError):
        chararc.write_fmm_mod({"Em/pl00.udas": b"x"}, game, {"name": "Leon mod"}, str(out))
    assert (out / "BIO4").is_dir() and (out / "keep.txt").exists()


@pytest.fixture
def fluffy_install(tmp_path, monkeypatch):
    """A game with a Fluffy mod installed over Em/pl00.udas, and Fluffy's own
    folder holding the original in Backup."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    root = tmp_path / "Resident Evil 4"
    (root / "BIO4" / "Em").mkdir(parents=True)
    (root / "BIO4" / "Em" / "pl00.udas").write_bytes(b"installed by a mod")
    (root / "BIO4" / "Em" / "pl02.udas").write_bytes(b"untouched")
    (root / "ModdedByFluffyModManager.txt").write_text("x")
    fmm = tmp_path / "modmanager" / "Games" / "RE4"
    (fmm / "Mods").mkdir(parents=True)
    (fmm / "Backup" / "BIO4" / "Em").mkdir(parents=True)
    (fmm / "Backup" / "BIO4" / "Em" / "pl00.udas").write_bytes(b"original")
    (fmm / "installed.ini").write_text(
        f"GameInstallPath={root}\n\n[mask mod]\nfile=BIO4\\Em\\pl00.udas\n")
    return root, fmm


def tmp_path_factory_root(root):
    return root.parent


def test_with_a_fluffy_mod_installed_exports_read_the_originals(fluffy_install):
    """Exporting with the previous version of the mod installed took the mod
    for the original: textures were appended after the mod's, and the packs
    grew with every re-export."""
    from albam.engines.cie import fluffy
    root, fmm = fluffy_install
    game = chararc.GameFiles(str(root / "BIO4"))
    with pytest.raises(chararc.ArcError, match="Fluffy"):
        game.payload("Em/pl00.udas")            # Fluffy's folder not known yet: refuse, never guess
    assert fluffy.remember_mods_dir(str(fmm / "Mods")) == str(fmm)
    game = chararc.GameFiles(str(root / "BIO4"))
    assert game.payload("Em/pl00.udas") == b"original"
    assert game.payload("Em/pl02.udas") == b"untouched"
    ini = (fmm / "installed.ini").read_text()
    (fmm / "installed.ini").write_text("")            # Fluffy mid-rewrite: its backup still counts
    assert chararc.GameFiles(str(root / "BIO4")).payload("Em/pl00.udas") == b"original"
    (fmm / "installed.ini").write_text(ini.replace(str(root), str(root) + "\\"))   # trailing slash
    assert chararc.GameFiles(str(root / "BIO4")).payload("Em/pl00.udas") == b"original"
    from albam.engines.cie.textures import _original_path
    other = tmp_path_factory_root(root) / "Other game" / "BIO4" / "Em"
    other.mkdir(parents=True)
    (other.parent.parent / "ModdedByFluffyModManager.txt").write_text("x")
    (other / "x.lfs").write_bytes(b"x")
    assert _original_path(str(other / "x.lfs")) == str(other / "x.lfs")   # unknown: warn, never block
    (root / "ModdedByFluffyModManager.txt").unlink()   # nothing installed: the install is the original
    assert chararc.GameFiles(str(root / "BIO4")).payload("Em/pl00.udas") == b"installed by a mod"


def test_with_a_fluffy_mod_installed_new_slots_go_on_the_original_tpl(fluffy_install):
    """The VFS reads the installed (modded) pl00.udas, whose .tpl already
    had slots for an earlier build's textures: re-exported, those slots
    pointed past the end of the original pack."""
    from albam.engines.cie import fluffy
    from albam.engines.cie.lfs_decompress import xcompress_compress_re4hd
    from albam.engines.cie.textures import TextureExport
    root, fmm = fluffy_install
    fluffy.remember_mods_dir(str(fmm / "Mods"))
    modded = _build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1, 29, 30))])
    original = _build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1))])
    installed = root / "BIO4" / "Em" / "pl00.udas.lfs"
    installed.write_bytes(xcompress_compress_re4hd(modded, compress=False))
    (fmm / "Backup" / "BIO4" / "Em" / "pl00.udas.lfs").write_bytes(
        xcompress_compress_re4hd(original, compress=False))
    (fmm / "installed.ini").write_text((fmm / "installed.ini").read_text() + "file=BIO4\\Em\\pl00.udas.lfs\n")
    tpl_vfile = SimpleNamespace(root_vfile=SimpleNamespace(absolute_path=str(installed)),
                                relative_path="pl00_001.tpl", display_name="pl00_001.tpl",
                                get_bytes=lambda: _tpl(0, 1, 29, 30))
    export = SimpleNamespace(_tpl_vfile=tpl_vfile)
    assert TextureExport._original_tpl_bytes(export) == _tpl(0, 1)


def test_an_image_the_installed_mod_put_in_a_slot_is_not_the_game_s(fluffy_install):
    """Imported with "RE2 Ada mod v3" installed, the images of its slots 9-13
    (past the game's .tpl) and of slot 0 and 6 (the game's slots, holding the
    mod's textures 38 and 39) were exported as the game's slots: unchanged,
    their textures were never written, and the package only worked with v3
    installed (07/12/2026). They are new images to the game."""
    from albam.engines.cie.textures import TextureExport
    export = SimpleNamespace(_tpl_vfile=object(), _original_slots=lambda: read_tpl(_tpl(0, 1))[1])

    def image(index):
        return SimpleNamespace(pack_id=f"{PACK_ID:08x}", pack_entry=f"{PACK_ID:08x}_{index:03d}.dds")

    assert TextureExport._game_holds(export, 0, image(0))
    assert TextureExport._game_holds(export, 1, image(1))
    assert not TextureExport._game_holds(export, 1, image(38))       # the mod's image in a game slot
    assert not TextureExport._game_holds(export, 2, image(2))        # a slot the game's .tpl lacks
    # an image with only a slot (none recorded from a pack) keeps its slot
    assert TextureExport._game_holds(export, 1, SimpleNamespace(pack_id="", pack_entry=""))
    assert TextureExport._game_holds(export, 7, SimpleNamespace(pack_id="", pack_entry=""))


def test_a_mod_uninstalled_after_import_is_not_read_from_the_vfs(fluffy_install):
    """Blender mounted the cutscene while a build of the mod was installed,
    then the mod was uninstalled: the VFS still held the mod's .tpl, whose
    slots named textures 33-36 the restored pack no longer has."""
    from albam.engines.cie.lfs_decompress import xcompress_compress_re4hd
    from albam.engines.cie.textures import TextureExport
    root, _fmm = fluffy_install
    (root / "ModdedByFluffyModManager.txt").unlink()           # nothing installed any more
    installed = root / "BIO4" / "Em" / "pl00.udas.lfs"
    installed.write_bytes(xcompress_compress_re4hd(
        _build_udas([("BIN", b"MESH0..." * 10), ("TPL", _tpl(0, 1))]), compress=False))
    tpl_vfile = SimpleNamespace(root_vfile=SimpleNamespace(absolute_path=str(installed)),
                                relative_path="pl00_001.tpl", display_name="pl00_001.tpl",
                                get_bytes=lambda: _tpl(0, 1, 29, 30))     # mounted with the mod
    export = SimpleNamespace(_tpl_vfile=tpl_vfile)
    assert TextureExport._original_tpl_bytes(export) == _tpl(0, 1)


def test_fluffy_never_sees_a_half_written_mod(game, tmp_path):
    """Fluffy installed a mod while its HD pack was still being compressed:
    new model + old pack without the new textures = crash. Nothing may appear
    in the mod folder until every file is done."""
    out = tmp_path / "Mods" / "mask mod"
    seen = []
    chararc.write_fmm_mod({"Em/pl00.udas": b"u", "ImagePackHD/01000000.pack.yz2": b"p"}, game,
                          {"name": "mask mod"}, str(out),
                          progress=lambda *_: seen.append(out.exists() and any(out.iterdir())))
    assert seen == [False, False]
    assert (out / "modinfo.ini").exists() and (out / "BIO4" / "ImagePackHD").is_dir()


def test_a_texture_slot_filled_in_blender_turns_its_material_flag_on():
    from albam.engines.cie.mesh import NO_TEXTURE, _synced_material_flag
    carried = SimpleNamespace(bump_map=NO_TEXTURE, opacity_map=3, custom_specular_map=NO_TEXTURE)
    written = SimpleNamespace(material_flag=0x04 | 0x02, bump_map=6, opacity_map=NO_TEXTURE,
                              custom_specular_map=NO_TEXTURE)
    # normal map added -> 0x01 on; alpha removed -> 0x04 off; generic specular untouched
    assert _synced_material_flag(carried, written) == 0x01 | 0x02
    unchanged = SimpleNamespace(material_flag=0x0B, bump_map=NO_TEXTURE, opacity_map=3,
                                custom_specular_map=NO_TEXTURE)
    assert _synced_material_flag(carried, unchanged) == 0x0B   # odd shipped flags stay as they are


def test_a_new_normal_map_keeps_its_alpha(tmp_path):
    """RE4 keeps the normal's Y in alpha; a new normal map was written as DXT1."""
    from albam.engines.cie.textures import _encode_keeping_alpha
    img = bpy.data.images.new("albam-test-normal", 8, 8, alpha=True)
    try:
        dxt1 = bytearray(FAKE_DDS)
        dxt1[84:88] = b"DXT1"
        data, ext = _encode_keeping_alpha(img, bytes(dxt1))
        assert ext == "dds" and data[84:88] == b"DXT5"
        data, ext = _encode_keeping_alpha(img, FAKE_TGA)
        assert ext == "tga" and data[16] == 32
    finally:
        bpy.data.images.remove(img)


def test_reading_game_files_never_leaves_them_locked(tmp_path):
    """Export Character ARC reads the install's .lfs files; a handle left open
    kept pl00.udas.lfs locked while Blender ran, and Fluffy could not install."""
    import gc
    from albam.engines.cie.archive import _read_payload, pack_entry_count
    from albam.engines.cie.lfs_decompress import xcompress_compress_re4hd
    udas = tmp_path / "pl00.udas.lfs"
    udas.write_bytes(xcompress_compress_re4hd(b"payload " * 64))
    pack = tmp_path / "01000000.pack.yz2.lfs"
    pack.write_bytes(xcompress_compress_re4hd(_build_pack(PACK_ID, [(FAKE_DDS, 1)])))
    gc.disable()
    try:
        _read_payload(str(udas))
        assert pack_entry_count(str(pack)) == 1
        for path in (udas, pack):   # what Fluffy does: replace the file
            os.replace(str(path), str(path) + ".moved")
    finally:
        gc.enable()


def test_a_fluffy_mod_compresses_what_the_install_ships_compressed(game, tmp_path):
    from albam.engines.cie.lfs_decompress import xcompress_compress_re4hd, xcompress_decompress_re4hd
    from albam.engines.cie.structs.lfs import Lfs
    em = os.path.join(game.bio4, "Em")
    original = open(os.path.join(em, "pl00.udas"), "rb").read()
    with open(os.path.join(em, "pl00.udas.lfs"), "wb") as f:
        f.write(xcompress_compress_re4hd(original))
    os.remove(os.path.join(em, "pl00.udas"))
    out = tmp_path / "Leon mod"
    payload = b"edited udas payload " * 50
    written = chararc.write_fmm_mod({"Em/pl00.udas": payload}, game, {"name": "x"}, str(out))
    assert written == ["BIO4/Em/pl00.udas.lfs"]
    lfs = Lfs.from_file(str(out / "BIO4" / "Em" / "pl00.udas.lfs"))
    lfs._read()
    assert bytes(xcompress_decompress_re4hd(lfs.chunks)) == payload


# ----------------------------------------------------------- real install
@pytest.mark.parametrize("rel, expected", [
    ("Em/pl01.udas", ("cutscene.normal", "Evd/r117s00.evd")),
    ("Em/pl05.udas", ("cutscene.popstar", "Evd/s117s00.evd")),
    ("Em/pl15.udas", ("cutscene.popstar", "Evd/s117s00.evd")),
    ("Em/pl11.udas", ("cutscene.normal", "Evd/r117s00.evd")),
    ("Em/pl21.udas", ("cutscene.normal", "Evd/r117s00.evd")),   # a layout twin
    ("Em/pl00.udas", None),
    ("Em/pl17.udas", None),
])
def test_ashley_s_gameplay_models_lead_to_her_cutscene_model(rel, expected):
    found = assembly.cutscene_source_for(rel)
    assert (found and (found[0]["id"], found[1])) == expected


def test_whole_ashley_import_brings_her_cutscene_model(pytestconfig, _clean_scene):  # noqa: F811
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    path = os.path.join(dirs["re4uhd"], "BIO4", "Em", "pl05.udas.lfs")
    if not os.path.isfile(path):
        skip_missing("Em/pl05.udas is not in this install")
    _mount("re4uhd", path)
    try:
        assert bpy.ops.albam.import_character(simple=False) == {"FINISHED"}
        col = next(c for c in bpy.data.collections if c.get(assembly.ASSEMBLY_PROPERTY))
        assert col[assembly.ASSEMBLY_PROPERTY].startswith("s117s00.evd")
        assert len(assembly.assembly_assets(col)) == 6
    finally:
        _remove_assemblies()


def _mount(local_app_id, archive_path):
    vfs = bpy.context.scene.albam.vfs
    bpy.context.scene.albam.apps.app_selected = local_app_id
    root = vfs.add_real_file(local_app_id, archive_path)
    vfs.file_list_selected_index = vfs.file_list.find(root.name)
    return root


def _remove_assemblies():
    for col in list(bpy.data.collections):
        if col.get(assembly.ASSEMBLY_PROPERTY) or col.get(assembly.GROUP_PROPERTY):
            bpy.data.collections.remove(col)


def test_importing_a_whole_character_brings_every_mesh_part_once(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    expected = sum(1 for vf in bpy.context.scene.albam.vfs.file_list
                   if vf.tree_node.root_id == root.name and not vf.is_root and
                   vf.display_name.lower().endswith(".bin") and assembly.is_mesh_bin(vf.get_bytes()))
    try:
        col, by_group = assembly.import_character(bpy.context, root)
        assets = assembly.assembly_assets(col)
        assert len(assets) == expected == sum(len(v) for v in by_group.values())
        assert len({a.albam_asset.relative_path for a in assets}) == expected
        assert all(assembly.is_unedited(a) for a in assets)
    finally:
        _remove_assemblies()


def test_a_whole_character_export_packages_only_the_edited_part(
        game_root, local_app_id, local_archive_path_hash, _clean_scene, tmp_path):  # noqa: F811
    from albam.engines.cie.chararc_ui import export_whole_character
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    if chararc.bio4_relative(archive_path)[0] is None:
        skip_missing("this dataset's archive is not inside a BIO4 folder")
    root = _mount(local_app_id, archive_path)
    try:
        col, _ = assembly.import_character(bpy.context, root)
        assets = assembly.assembly_assets(col)
        edited = assets[-1]
        for m in assembly.asset_meshes(edited):
            for v in m.data.vertices:
                v.co.z += 0.01
        assert not assembly.is_unedited(edited)
        files, skipped = export_whole_character(col)
        names = [n for n, _ in files if n.lower().endswith(".bin")]
        assert names == [os.path.basename(edited.albam_asset.relative_path)]
        assert len(skipped) == len(assets) - 1
    finally:
        _remove_assemblies()


def test_parts_the_catalog_knows_import_with_its_tpl(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    """Leon's hand poses imported with the radio's .tpl (a phone keypad on
    the glove) because choose_tpl prefers the .tpl that follows; the catalog
    now names the one they use, and import must honour it."""
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    _bio4, rel = chararc.bio4_relative(archive_path)
    _char, target = chararc.catalog_lookup(rel or "")
    overrides = (target or {}).get("tpl_overrides") or {}
    if not overrides:
        return   # nothing the catalog corrects in this archive
    root = _mount(local_app_id, archive_path)
    try:
        col, _ = assembly.import_character(bpy.context, root)
        checked = 0
        for asset in assembly.assembly_assets(col):
            name = os.path.basename(asset.albam_asset.relative_path)
            if name in overrides:
                mesh = assembly.asset_meshes(asset)[0]
                props = mesh.data.albam_custom_properties.get_custom_properties_for_appid("re4uhd")
                assert props.tpl_id == overrides[name], f"{name} imported with {props.tpl_id}"
                checked += 1
        assert checked == len(overrides)
    finally:
        _remove_assemblies()


def _islands_mesh(name, n_islands, side):
    """n separate side x side grids with UVs, as one mesh object."""
    verts, faces = [], []
    for k in range(n_islands):
        base = len(verts)
        for y in range(side):
            for x in range(side):
                verts.append((x * 0.001, y * 0.001, k * 0.01))
        for y in range(side - 1):
            for x in range(side - 1):
                a = base + y * side + x
                faces.append((a, a + 1, a + side + 1, a + side))
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    layer = me.uv_layers.new(name="uv")
    for loop in me.loops:
        co = me.vertices[loop.vertex_index].co
        layer.data[loop.index].uv = (co.x * 10 % 1, co.y * 10 % 1)
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def test_the_corner_estimate_tracks_the_exporter(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    try:
        col, _ = assembly.import_character(bpy.context, root)
        export = blender_registry_export()
        for asset in assembly.assembly_assets(col)[:6]:
            meshes = assembly.asset_meshes(asset)
            if len(meshes) != 1:
                continue
            data = next(v for v in export(asset) if (v.relative_path or "").endswith(".bin"))
            b = Re4UhdBin.from_bytes(data.data_bytes)
            b._read()
            written = len(b.vertex_positions)
            estimate = assembly.estimate_corners(meshes[0].data)
            assert estimate == written, (asset.name, written, estimate)
    finally:
        _remove_assemblies()


def blender_registry_export():
    from albam.registry import blender_registry
    return blender_registry.export_registry[("re4uhd", "bin")]


@pytest.mark.parametrize("islands,side", [(10, 60), (1, 200)], ids=["many-islands", "one-connected-mesh"])
def test_a_part_edited_past_the_corner_limit_spills_into_its_group(
        game_root, local_app_id, local_archive_path_hash, _clean_scene, islands, side):  # noqa: F811
    """Ada's body replaced with a 97857-corner model: one .bin counts
    corners in 16 bits, but the body group's other parts can take the rest.
    A model that is one connected mesh is cut into patches that fit."""
    from albam.engines.cie.chararc_ui import export_whole_character
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    if chararc.bio4_relative(archive_path)[0] is None:
        skip_missing("this dataset's archive is not inside a BIO4 folder")
    root = _mount(local_app_id, archive_path)
    try:
        col, by_group = assembly.import_character(bpy.context, root)
        body = [a for a in by_group.get("body", []) if assembly.asset_meshes(a)]
        if len(body) < 2:
            return   # nowhere to spill to in this archive
        main = assembly.asset_meshes(body[0])[0]
        extra = _islands_mesh("albam-test-heavy", islands, side)   # > 64000 corners on top
        extra.vertex_groups.new(name="0").add(range(len(extra.data.vertices)), 1.0, "REPLACE")
        extra.data.materials.append(main.data.materials[0])
        with bpy.context.temp_override(active_object=main, object=main, selected_objects=[main, extra],
                                       selected_editable_objects=[main, extra]):
            bpy.ops.object.join()
        assert assembly.estimate_corners(main.data) > assembly.MAX_PART_CORNERS
        files, _skipped = export_whole_character(col)
        bins = {n: d for n, d in files if n.lower().endswith(".bin")}
        assert len(bins) >= 2, "the extra geometry went into another body part"
        for name, data in bins.items():
            b = Re4UhdBin.from_bytes(data)
            b._read()
            assert len(b.vertex_positions) <= 0xFFFF, name
        assert json.loads(col.get("cie.last_spill"))
    finally:
        _remove_assemblies()


def test_a_body_replaced_whole_spills_into_the_parts_it_hid(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    """Leon's body (pl08_000) replaced with a 171712-corner model, "Replace
    whole group": the group's other parts are hidden - each a single
    triangle on one bone, which read as a rigid attachment (the knife), so
    the spill found no part to move the extra geometry to."""
    from albam.engines.cie.chararc_ui import export_whole_character
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    if chararc.bio4_relative(archive_path)[0] is None:
        skip_missing("this dataset's archive is not inside a BIO4 folder")
    root = _mount(local_app_id, archive_path)
    try:
        col, by_group = assembly.import_character(bpy.context, root)
        body = [a for a in by_group.get("body", []) if assembly.asset_meshes(a)]
        if len(body) < 2:
            return   # nowhere to spill to in this archive
        main = assembly.asset_meshes(body[0])[0]
        # Several meshes, as her model came (holster, shirt, radio...): with
        # the largest one's geometry moved, the rest still overflow the part.
        heavy = [_islands_mesh(f"albam-test-heavy{i}", 5, 60) for i in range(3)]
        for obj in heavy:
            obj.vertex_groups.new(name="0").add(range(len(obj.data.vertices)), 1.0, "REPLACE")
            obj.data.materials.append(main.data.materials[0])
        report = replace.replace_part(heavy, body[0], whole_group=True)
        assert report["hidden"]
        corners = [assembly.estimate_corners(o.data) for o in heavy]
        assert sum(corners) - max(corners) > assembly.MAX_PART_CORNERS
        files, _skipped = export_whole_character(col)
        bins = {n: d for n, d in files if n.lower().endswith(".bin")}
        assert len(bins) >= 2, "the extra geometry went into a hidden body part"
        for name, data in bins.items():
            b = Re4UhdBin.from_bytes(data)
            b._read()
            assert len(b.vertex_positions) <= 0xFFFF, name
    finally:
        _remove_assemblies()


def test_leon_s_body_never_spills_into_rigidly_drawn_parts(pytestconfig, _clean_scene):  # noqa: F811
    """Leon's RE8 body over the corner limit, spilled into pl08_006/012 (one
    weight combination each in the game's file): in game those pieces came out
    shattered. With no other body part to take the rest, the export stops and
    says how far to reduce."""
    from albam.engines.cie.chararc_ui import export_whole_character
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    path = os.path.join(dirs["re4uhd"], "BIO4", "Em", "pl08.udas.lfs")
    if not os.path.isfile(path):
        skip_missing("Em/pl08.udas is not in this install")
    root = _mount("re4uhd", path)
    try:
        col, by_group = assembly.import_character(bpy.context, root)
        body = [a for a in by_group.get("body", []) if assembly.asset_meshes(a)]
        rigid = {assembly.entry_number(a) for a in body if assembly.drawn_rigidly(a)}
        assert {6, 12} <= rigid
        main = assembly.asset_meshes(body[0])[0]
        heavy = [_islands_mesh(f"albam-test-heavy{i}", 5, 60) for i in range(3)]
        for obj in heavy:
            obj.vertex_groups.new(name="0").add(range(len(obj.data.vertices)), 1.0, "REPLACE")
            obj.data.materials.append(main.data.materials[0])
        replace.replace_part(heavy, body[0], whole_group=True)
        with pytest.raises(ValueError, match=r"reduce it to about 6\d{4} face corners"):
            export_whole_character(col)
    finally:
        _remove_assemblies()


def test_ungrouped_accessories_go_whole_into_free_rigid_parts(pytestconfig, _clean_scene):  # noqa: F811
    """Leon's RE8 body with "Don't group meshes by vertex format": the vest's
    grenades, magazines and radio went whole into pl08_006/012, held by one
    bone (the game draws those parts with a single weight blend), and the
    body fit with no Decimate - played fine in game (teste 7)."""
    from albam.engines.cie.chararc_ui import export_whole_character
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    path = os.path.join(dirs["re4uhd"], "BIO4", "Em", "pl08.udas.lfs")
    if not os.path.isfile(path):
        skip_missing("Em/pl08.udas is not in this install")
    root = _mount("re4uhd", path)
    settings = bpy.context.scene.albam.export_settings
    try:
        col, by_group = assembly.import_character(bpy.context, root)
        body = [a for a in by_group.get("body", []) if assembly.asset_meshes(a)]
        main = assembly.asset_meshes(body[0])[0]
        shirt, vest = _islands_mesh("albam-test-shirt", 4, 60), _islands_mesh("albam-test-vest", 4, 60)
        props = _islands_mesh("albam-test-props", 5, 60)
        for obj in (shirt, vest):
            for bone in ("1", "2", "3", "17"):
                obj.vertex_groups.new(name=bone).add(range(len(obj.data.vertices)), 0.25, "REPLACE")
        props.vertex_groups.new(name="2").add(range(len(props.data.vertices)), 0.8, "REPLACE")
        props.vertex_groups.new(name="1").add(range(len(props.data.vertices)), 0.2, "REPLACE")
        for obj in (shirt, vest, props):
            obj.data.materials.append(main.data.materials[0])
        replace.replace_part([shirt, vest, props], body[0], whole_group=True, transfer=False)
        settings.no_vf_grouping = True
        files, _skipped = export_whole_character(col)
        bins = {}
        for name, data in files:
            if name.lower().endswith(".bin"):
                b = Re4UhdBin.from_bytes(data)
                b._read()
                bins[name.rsplit("/", 1)[-1]] = b
        assert len(bins["pl08_000.bin"].vertex_positions) <= 0xFFFF
        moved = [b for n, b in bins.items()
                 if n in ("pl08_006.bin", "pl08_012.bin") and len(b.vertex_positions) > 1000]
        assert moved, "the accessories went into a free rigid part"
        for b in moved:
            assert len(b.weights) == 1 and b.weights[0].bone_ids[0] == 2 and b.weights[0].weights[0] == 100
        assert json.loads(col.get("cie.last_ungrouped"))
    finally:
        settings.no_vf_grouping = False
        _remove_assemblies()


def test_a_part_with_too_many_weight_combinations_is_fitted_on_export(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    """Leon's RE8 body, decimated: Decimate blends weights, and the body
    parts came out with 357/501/649 weight combinations - the export only
    warned, and in game the model broke into hundreds of pieces."""
    import random
    from albam.engines.cie.chararc_ui import export_whole_character
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    try:
        col, by_group = assembly.import_character(bpy.context, root)
        body = next(a for a in by_group.get("body", []) if assembly.asset_meshes(a))
        mesh = assembly.asset_meshes(body)[0]
        bones = [g for g in mesh.vertex_groups if g.name.isdigit()][:4]
        if len(bones) < 3 or len(mesh.data.vertices) < 600:
            return
        rnd = random.Random(7)
        for v in mesh.data.vertices:
            for g in list(v.groups):
                mesh.vertex_groups[g.group].remove([v.index])
            a, b, c = rnd.sample(bones, 3)
            w = rnd.randint(1, 98)
            a.add([v.index], w / 100, "REPLACE")
            b.add([v.index], (99 - w) / 100, "REPLACE")
            c.add([v.index], 0.01, "REPLACE")
        assert replace.count_weight_maps([mesh]) > 255
        files, _skipped = export_whole_character(col)
        data = dict(files)[os.path.basename(body.albam_asset.relative_path)]
        b = Re4UhdBin.from_bytes(data)
        b._read()
        assert len(b.weights) <= 255
    finally:
        _remove_assemblies()


def test_a_single_part_export_fits_too_many_weight_combinations(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    """The plain Export of one part (a model imported part by part) fits
    weights past 255 combinations too - it used to only warn."""
    import random
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    try:
        _col, by_group = assembly.import_character(bpy.context, root)
        body = next(a for a in by_group.get("body", []) if assembly.asset_meshes(a))
        mesh = assembly.asset_meshes(body)[0]
        bones = [g for g in mesh.vertex_groups if g.name.isdigit()][:4]
        if len(bones) < 3 or len(mesh.data.vertices) < 600:
            return
        rnd = random.Random(7)
        for v in mesh.data.vertices:
            for g in list(v.groups):
                mesh.vertex_groups[g.group].remove([v.index])
            a, b, c = rnd.sample(bones, 3)
            w = rnd.randint(1, 98)
            a.add([v.index], w / 100, "REPLACE")
            b.add([v.index], (99 - w) / 100, "REPLACE")
            c.add([v.index], 0.01, "REPLACE")
        assert replace.count_weight_maps([mesh]) > 255
        data = next(v for v in blender_registry_export()(body) if (v.relative_path or "").endswith(".bin"))
        b = Re4UhdBin.from_bytes(data.data_bytes)
        b._read()
        assert len(b.weights) <= 255
    finally:
        _remove_assemblies()


def test_a_single_part_export_names_flat_shaded_meshes(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    from albam.engines.cie.mesh import AlbamExportWarning
    from tests.cie.test_simple_view import _sphere
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    try:
        _col, by_group = assembly.import_character(bpy.context, root)
        body = next(a for a in by_group.get("body", []) if assembly.asset_meshes(a))
        main = assembly.asset_meshes(body)[0]
        flat = _sphere("albam-test-flat-part", False)
        flat.data.materials.append(main.data.materials[0])
        replace.replace_part([flat], body)
        with pytest.warns(AlbamExportWarning, match="flat shaded"):
            list(blender_registry_export()(body))
    finally:
        _remove_assemblies()


def test_export_only_visible_meshes_leaves_alternate_hand_poses_alone(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    """Leon's RE8 body mod: with "Export only visible meshes" on, the hand
    poses (pl08_015, 017-021), hidden in the viewport by design, were
    written as invisible triangles - the game crashed. Without the Simple
    view nothing protected them."""
    from albam.engines.cie.chararc_ui import export_whole_character
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    try:
        col, _ = assembly.import_character(bpy.context, root)
        alternates = [a for a in assembly._alt_collection_objects(col)
                      if a.get(assembly.GROUP_PROPERTY) and assembly.asset_meshes(a)]
        if not alternates:
            return   # no alternate poses in this archive
        settings = bpy.context.scene.albam.export_settings
        before = getattr(settings, "export_visible", False)
        settings.export_visible = True
        try:
            files, _skipped = export_whole_character(col)
        finally:
            settings.export_visible = before
        written = {n.rsplit("/", 1)[-1] for n, _d in files}
        for alt in alternates:
            name = os.path.basename(alt.albam_asset.relative_path)
            assert name not in written, f"{name} was written (hidden) though nobody edited it"
            assert not alt.get(replace.HIDDEN_PROPERTY), name
    finally:
        _remove_assemblies()


def test_a_new_mesh_attached_to_a_part_exports_with_it(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    try:
        col, _ = assembly.import_character(bpy.context, root)
        part = next(a for a in assembly.assembly_assets(col) if assembly.asset_meshes(a))
        part_mesh = assembly.asset_meshes(part)[0]
        mesh = bpy.data.meshes.new("albam-test-attach")
        mesh.from_pydata([(0, 0, 0), (0.1, 0, 0), (0, 0.1, 0)], [], [(0, 1, 2)])
        new = bpy.data.objects.new("albam-test-attach", mesh)
        bpy.context.scene.collection.objects.link(new)
        assembly.attach_mesh_to_part(new, part_mesh)
        assert new.parent == part and new in assembly.asset_meshes(part)
        assert new.vertex_groups and new.data.materials
        assert any(m.type == "ARMATURE" for m in new.modifiers) == any(
            m.type == "ARMATURE" for m in part_mesh.modifiers)
        assert not assembly.is_unedited(part)
    finally:
        _remove_assemblies()


def _new_image_on(mesh, name, color):
    """Bind a new solid-colour image to the diffuse slot of `mesh`'s first RE4 material."""
    from albam.engines.cie.replace import _shader_group
    mat = mesh.data.materials[0].copy()
    mesh.data.materials[0] = mat
    img = bpy.data.images.new(name, 64, 64, alpha=True)
    img.pixels[:] = list(color) * (64 * 64)
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = img
    mat.node_tree.links.new(tex.outputs["Color"], _shader_group(mat).inputs["Diffuse BM"])
    return img


def test_parts_sharing_a_tpl_exported_one_at_a_time_keep_each_other_s_textures(
        game_root, local_app_id, local_archive_path_hash, _clean_scene):  # noqa: F811
    """Ada's body over pl16_000 and pl16_010, both with new textures, exported
    part by part: each export started from the game's .tpl, both used slot 7
    and pack entry 33 on, and the second overwrote the first."""
    from albam.engines.cie import textures
    from albam.engines.cie.structs.re4_uhd_bin import Re4UhdBin
    from albam.engines.cie.tpl_io import read_tpl
    archive_path = resolve_archive_hashes(game_root, {local_archive_path_hash})[local_archive_path_hash]
    root = _mount(local_app_id, archive_path)
    try:
        col, by_group = assembly.import_character(bpy.context, root)

        def tpl_of(a):
            m = assembly.asset_meshes(a)[0]
            return m.data.albam_custom_properties.get_custom_properties_for_appid("re4uhd").tpl_id
        parts = [a for a in by_group.get("body", []) if assembly.asset_meshes(a) and tpl_of(a)]
        pair = next(((a, b) for i, a in enumerate(parts) for b in parts[i + 1:]
                     if tpl_of(a) == tpl_of(b)), None)
        if pair is None:
            return   # no two body parts share a .tpl here
        textures.reset_export_session()
        export = blender_registry_export()
        a, b = pair
        _new_image_on(assembly.asset_meshes(a)[0], "albam-test-new-a", (1, 0, 0, 1))
        _new_image_on(assembly.asset_meshes(b)[0], "albam-test-new-b", (0, 0, 1, 1))
        first = {(v.relative_path or "").lower(): v.data_bytes for v in export(a)}
        second = {(v.relative_path or "").lower(): v.data_bytes for v in export(b)}
        tpl_name = tpl_of(a).lower()
        slots_a = read_tpl(first[tpl_name])[1]
        slots_b = read_tpl(second[tpl_name])[1]
        assert len(slots_b) == len(slots_a) + 1, "the second export kept the first one's slot"
        kept = [(s.pack_id, s.texture_id) for s in slots_b[:len(slots_a)]]
        assert kept == [(s.pack_id, s.texture_id) for s in slots_a]
        new_entries = [n for n in second if n.endswith((".dds", ".tga"))]
        assert len(new_entries) == 2 and len(set(new_entries)) == 2, new_entries
        bin_a = Re4UhdBin.from_bytes(next(d for n, d in first.items() if n.endswith(".bin")))
        bin_a._read()
        assert max(m.diffuse_map for m in bin_a.materials) == len(slots_a) - 1
    finally:
        textures.reset_export_session()
        _remove_assemblies()


def test_a_part_rigid_on_one_bone_is_an_accessory_not_a_body_piece():
    """Ada's pl16_010 names the whole skeleton but sits on bone 10: the knife.
    Grouped with the body it received half of a replaced body - the trousers
    never showed, and drawing the knife crashed the game."""
    full = list(range(100))
    assert assembly.classify_part(full, 100, weighted_bones=[10]) == "accessories"
    assert assembly.classify_part(full, 100, weighted_bones=[1, 2, 3]) == "body"
    assert assembly.classify_part(full, 100) == "body"                    # weights unknown
    assert assembly.classify_part([9, 10], 100, weighted_bones=[10]) == "hands"   # a hand pose stays a hand


# A Leon-family skeleton: trunk 0-1-2, left arm 5..10, right arm 11..16, head
# 3-4 with loose facial bones, three-bone fingers on the hands.
SKELETON = {0: 255, 1: 0, 2: 1, 3: 2, 4: 3, 5: 2, 6: 5, 7: 6, 8: 7, 9: 8, 10: 9,
            11: 2, 12: 11, 13: 12, 14: 13, 15: 14, 16: 15,
            27: 4, 28: 4, 32: 4, 33: 4, 64: 4, 65: 4, 66: 4, 67: 4, 72: 4, 73: 72}
for _first, _hand in ((34, 10), (37, 10), (40, 10), (43, 10), (49, 16), (52, 16), (55, 16), (58, 16)):
    SKELETON.update({_first: _hand, _first + 1: _first, _first + 2: _first + 1})


def test_the_hand_bones_are_the_ones_holding_fingers():
    assert assembly.hand_bones_of(SKELETON) == {10, 16}


@pytest.mark.parametrize("table, weighted", [
    ([9, 10, 31], [9, 10]),                       # Ashley's left hand poses (a finger in the table)
    ([0, 1, 2, 5, 6, 7, 8, 9, 10], [10]),         # Ada pl0b/pl0c/pl02 left hand poses
    ([0, 1, 2, 11, 12, 13, 14, 15, 16], [16]),    # ... and right ones
    ([15, 16], [15, 16]),
])
def test_a_part_held_by_one_hand_is_a_hand(table, weighted):
    hands = assembly.hand_bones_of(SKELETON)
    assert assembly.classify_part(table, 100, weighted, hands, SKELETON) == "hands"


@pytest.mark.parametrize("table, weighted", [
    ([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 10], [10]),   # Ada's knife (bone 9 named twice)
    ([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11], [10]),  # Leon's knife (both arms in the table)
    ([0, 1, 2, 3, 4], [3, 4]),                       # a piece on the head bone, not a hand
])
def test_a_knife_or_a_head_piece_is_not_a_hand(table, weighted):
    hands = assembly.hand_bones_of(SKELETON)
    assert assembly.classify_part(table, 100, weighted, hands, SKELETON) != "hands"


@pytest.mark.parametrize("model, hands, not_hands", [
    ("Em/pl01.udas", {13, 14, 16, 17, 163}, set()),            # Ashley: left poses were "head"
    ("Em/pl0b.udas", {13, 14, 15, 16, 17, 18, 19, 21, 147}, {10}),  # Mercenaries Ada: knife 010
    ("Em/pl02.udas", {14, 15}, set()),                          # Ada's dress
    ("Em/pl00.udas", {14, 16}, {9}),                            # Leon: knife 009
])
def test_real_hand_poses_are_hands_and_knives_are_not(pytestconfig, model, hands, not_hands):
    dirs = dict(e.split("::", 1) for e in (pytestconfig.getoption("game_dir") or []))
    if "re4uhd" not in dirs:
        skip_missing("No --game-dir supplied for re4uhd")
    game = chararc.GameFiles(os.path.join(dirs["re4uhd"], "BIO4"))
    if not game.exists(model):
        skip_missing(f"{model} is not in this install")
    entries = []
    for i, (e, b) in enumerate(chararc.udas_entries(game.payload(model))):
        if e == "BIN" and assembly.is_mesh_bin(b):
            entries.append((SimpleNamespace(display_name=f"{i:03d}"), assembly.bin_bone_ids(b),
                            assembly.bin_weighted_bones(b), assembly.bin_bone_parents(b)))
    groups = {int(v.display_name): g for v, g, _ids, _alt in assembly.plan_parts(entries)}
    assert {i for i in hands if groups[i] != "hands"} == set()
    assert {i for i in not_hands if groups[i] == "hands"} == set()
