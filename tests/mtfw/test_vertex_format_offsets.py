"""The per-app vertex format id offset: translate on import, back on export.

No game data needed - these are plain objects carrying only the fields
_canonicalize_vertex_formats() reads. The point of the mechanism is that a game
numbering its vertex formats differently is *declared* rather than inferred from
a version, so the cases below are the whole contract: translate for the app that
declares an offset, leave every other app and version alone, and refuse a format
nothing can decode instead of importing a model with no meshes.
"""
from types import SimpleNamespace

import pytest

DMC4SE_FORMAT = 0x14D40021      # retail DMC4SE id
CANONICAL_FORMAT = 0x14D40020   # the same format as the rest of the 21x family ids it
SHAPE_KEY_FORMAT = 0x4325A03E   # mod-21.ksy parses it, VERTEX_FORMATS_MAPPER omits it
UNKNOWN_FORMAT = 0xDEADBEEF


def _mod(version, formats):
    return SimpleNamespace(
        header=SimpleNamespace(version=version, num_meshes=len(formats)),
        meshes_data=SimpleNamespace(
            meshes=[SimpleNamespace(vertex_format=f) for f in formats]),
    )


def _formats(mod):
    return [m.vertex_format for m in mod.meshes_data.meshes]


def test_offsets_translate_both_ways():
    from albam.engines.mtfw.mesh import (
        _to_canonical_vertex_format, _to_file_vertex_format)

    assert _to_canonical_vertex_format("dmc4se", DMC4SE_FORMAT) == CANONICAL_FORMAT
    assert _to_file_vertex_format("dmc4se", CANONICAL_FORMAT) == DMC4SE_FORMAT
    # an app that declares no offset is untouched in both directions
    assert _to_canonical_vertex_format("rev2", CANONICAL_FORMAT) == CANONICAL_FORMAT
    assert _to_file_vertex_format("rev2", CANONICAL_FORMAT) == CANONICAL_FORMAT


def test_import_translates_the_app_that_declares_an_offset():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    mod = _mod(210, [DMC4SE_FORMAT, DMC4SE_FORMAT])
    _canonicalize_vertex_formats("dmc4se", mod)
    assert _formats(mod) == [CANONICAL_FORMAT, CANONICAL_FORMAT]


def test_import_leaves_every_other_app_and_version_alone():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    mod = _mod(210, [CANONICAL_FORMAT])
    _canonicalize_vertex_formats("rev2", mod)
    assert _formats(mod) == [CANONICAL_FORMAT]

    # not a mod-21x version at all: 153/156 carry no vertex_format of this kind
    mod = _mod(156, [0xABCD])
    _canonicalize_vertex_formats("re5", mod)
    assert _formats(mod) == [0xABCD]


def test_import_accepts_a_format_only_the_ksy_switch_knows():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    mod = _mod(210, [SHAPE_KEY_FORMAT])
    _canonicalize_vertex_formats("umvc3", mod)
    assert _formats(mod) == [SHAPE_KEY_FORMAT]


@pytest.mark.parametrize("app_id, vertex_format", [
    ("dmc4se", UNKNOWN_FORMAT),        # id nothing declares a layout for
    ("rev2", DMC4SE_FORMAT),           # a DMC4SE file opened as the wrong app
])
def test_import_refuses_a_format_it_cannot_decode(app_id, vertex_format):
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats
    from albam.exceptions import AlbamCheckFailure

    with pytest.raises(AlbamCheckFailure) as raised:
        _canonicalize_vertex_formats(app_id, _mod(210, [vertex_format]))
    assert hex(vertex_format) in raised.value.details, (
        "the failure has to name the id it could not decode")


def test_a_model_with_no_meshes_is_not_an_error():
    from albam.engines.mtfw.mesh import _canonicalize_vertex_formats

    _canonicalize_vertex_formats("dmc4se", SimpleNamespace(
        header=SimpleNamespace(version=210, num_meshes=0), meshes_data=None))
