"""The catalog's Ashley: her cutscene models (normal outfit in the r*.evd
cutscenes, Pop Star in the s*.evd ones), which gameplay part each cutscene
part feeds, and Pop Star's second gameplay copy (pl15)."""
from albam.engines.cie import chararc


def _ashley_targets():
    return {t["id"]: t for t in chararc.load_catalog()["characters"]["ashley"]["targets"]}


def test_ashley_has_a_cutscene_target_per_outfit_paired_with_gameplay():
    targets = _ashley_targets()
    for target_id, model, stem in (("cutscene.normal", "Em/pl01.udas", "pl01"),
                                   ("cutscene.popstar", "Em/pl05.udas", "pl05")):
        cut = targets[target_id]
        assert len(cut["cutscenes"]) == 27
        assert len(cut["parts"]) == 6
        assert cut["gameplay"]["model"] == model
        assert set(cut["gameplay"]["parts"]) == set(cut["parts"])
        assert all(v.startswith(stem + "_") for v in cut["gameplay"]["parts"].values())


def test_ashley_gameplay_targets_point_at_their_cutscene_and_twin():
    targets = _ashley_targets()
    assert targets["gameplay.normal"]["cutscene_target"] == "cutscene.normal"
    assert targets["gameplay.popstar"]["cutscene_target"] == "cutscene.popstar"
    assert targets["gameplay.popstar"]["twins"] == ["Em/pl15.udas"]
    assert targets["gameplay.normal"]["twins"] == ["Em/pl11.udas"]   # the castle's copy


def test_an_ashley_cutscene_file_resolves_to_her_outfit_when_asked_for_her():
    """Leon is in the same cutscenes: by file alone, the lookup keeps
    answering Leon (as before); asked for Ashley, it answers her outfit."""
    assert chararc.catalog_lookup("Evd/s117s00.evd")[0] == "leon"
    assert chararc.catalog_lookup("Evd/s117s00.evd", char_id="ashley")[1]["id"] == "cutscene.popstar"
    assert chararc.catalog_lookup("Evd/r117s00.evd", char_id="ashley")[1]["id"] == "cutscene.normal"
