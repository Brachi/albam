"""A vertex format id packs a layout hash and a per-game list index.

    id = (hash of the input layout's mfx name << 12) | its index in that game's list

The hash names the declaration (``IASkinTB4wt``, ``IANonSkinB``, ...) and is what
decides the vertex fields; the index is only a position in a list, and lists
drift. DMC4SE numbers every input layout one position later than RE6/REV2/DD/
UMVC3 - which all agree - so its files say ``0xA8FAB019`` where albam's tables
say ``0xA8FAB018``. That is why the parser keys on the hash and why these tests
keep the two halves apart: a drifted index must still land on the same layout,
and an export must be able to put a game's own index back.

No game data needed - the shader-object catalogue is committed.
"""
from types import SimpleNamespace

import pytest

# IASkinTB4wt, as DMC4SE writes it and as albam's tables key it
DMC4SE_ID = 0x14D40021
CANONICAL_ID = 0x14D40020
SHAPE_KEY_ID = 0x4325A03E       # parsed by the ksy, absent from VERTEX_FORMATS_MAPPER
UNKNOWN_ID = 0xDEADBEEF


def _mod(version, formats, vtypes=None):
    """A model shaped the way the ksy gives it.

    153/156 meshes point at a material whose `vtype` (0..5) is the layout; their
    own `vertex_format` is not a field the file has.
    """
    materials = [SimpleNamespace(vtype=v) for v in (vtypes or [])]
    return SimpleNamespace(
        header=SimpleNamespace(version=version, num_meshes=len(formats)),
        meshes_data=SimpleNamespace(
            meshes=[SimpleNamespace(vertex_format=f, idx_material=i)
                    for i, f in enumerate(formats)]),
        materials_data=SimpleNamespace(materials=materials))


def _formats(mod):
    return [m.vertex_format for m in mod.meshes_data.meshes]


def test_the_hash_half_names_the_layout():
    """Every id albam knows is the mfx hash of "IA" + its label."""
    from albam.engines.mtfw.defines import get_shader_objects
    from albam.engines.mtfw.mesh import VERTEX_FORMATS_LABELS

    name_by_hash = {data["hash"]: name for name, data in get_shader_objects().items()}
    for vertex_format, label in VERTEX_FORMATS_LABELS.items():
        name = name_by_hash.get(vertex_format >> 12)
        assert name is not None, f"{hex(vertex_format)} ({label}) has no mfx layout"
        assert name == "IA" + label, (hex(vertex_format), label, name)


def test_albam_ids_carry_one_games_index():
    """The low bits are a real list index, not decoration: they are RE6's
    (and REV2's, DD's, UMVC3's - all equal) and never DMC4SE's."""
    from albam.engines.mtfw.defines import get_shader_objects
    from albam.engines.mtfw.mesh import VERTEX_FORMATS_LABELS

    data_by_hash = {data["hash"]: data for data in get_shader_objects().values()}
    for app_id in ("re6", "rev2", "dd", "umvc3"):
        for vertex_format in VERTEX_FORMATS_LABELS:
            index = data_by_hash[vertex_format >> 12]["apps"][app_id]["shader_object_index"]
            assert index == vertex_format & 0xFFF, (app_id, hex(vertex_format))
    for vertex_format in VERTEX_FORMATS_LABELS:
        index = data_by_hash[vertex_format >> 12]["apps"]["dmc4se"]["shader_object_index"]
        assert index != vertex_format & 0xFFF


def test_index_drift_does_not_change_the_layout():
    from albam.engines.mtfw.mesh import _to_canonical_vertex_format

    assert _to_canonical_vertex_format(DMC4SE_ID) == CANONICAL_ID
    for index in (0, 1, 7, 0x123, 0xFFF):
        drifted = ((DMC4SE_ID >> 12) << 12) | index
        assert _to_canonical_vertex_format(drifted) == CANONICAL_ID


def test_an_unknown_hash_has_no_layout():
    from albam.engines.mtfw.mesh import _to_canonical_vertex_format

    assert _to_canonical_vertex_format(UNKNOWN_ID) is None


def test_import_canonicalizes_by_hash():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    drifted = ((DMC4SE_ID >> 12) << 12) | 0x0BAD
    mod = _mod(210, [DMC4SE_ID, drifted, CANONICAL_ID])
    _canonicalize_vertex_formats("dmc4se", mod)
    assert _formats(mod) == [CANONICAL_ID] * 3


def test_import_leaves_other_versions_alone():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    # 153/156 carry no vertex format id at all: the layout is the material's
    # `vtype` (0..5), which the importer copies onto the mesh. The hash-keyed
    # rewrite must not run on those values - 2 alone is the layout, 0xABCD (which
    # even has a known hash half) is never looked at as an id.
    mod = _mod(156, [0xABCD], vtypes=[2])
    _canonicalize_vertex_formats("re5", mod)
    assert _formats(mod) == [2]

    # a mesh whose material the model does not carry is left as it came
    mod = _mod(156, [0xABCD])
    _canonicalize_vertex_formats("re5", mod)
    assert _formats(mod) == [0xABCD]


def test_import_accepts_a_layout_only_the_ksy_switch_knows():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    mod = _mod(210, [SHAPE_KEY_ID])
    _canonicalize_vertex_formats("umvc3", mod)
    assert _formats(mod) == [SHAPE_KEY_ID]


def test_import_refuses_a_layout_it_cannot_decode():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats
    from albam.exceptions import AlbamCheckFailure

    with pytest.raises(AlbamCheckFailure) as raised:
        _canonicalize_vertex_formats("dmc4se", _mod(210, [UNKNOWN_ID]))
    assert hex(UNKNOWN_ID) in raised.value.details, (
        "the failure has to name the id it could not decode")


def test_a_model_with_no_meshes_is_not_an_error():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    _canonicalize_vertex_formats("dmc4se", SimpleNamespace(
        header=SimpleNamespace(version=210, num_meshes=0), meshes_data=None))


def test_export_writes_the_games_own_index():
    from albam.engines.mtfw.mesh import _to_file_vertex_format

    # DMC4SE's list puts the layout one position later than albam's id says
    assert _to_file_vertex_format("dmc4se", CANONICAL_ID) == DMC4SE_ID
    # an app whose list matches albam's ids writes them unchanged
    assert _to_file_vertex_format("rev2", CANONICAL_ID) == CANONICAL_ID
    # and the input id's low bits are ignored: the game's index decides
    assert _to_file_vertex_format("dmc4se", ((CANONICAL_ID >> 12) << 12) | 0x7FF) == DMC4SE_ID
