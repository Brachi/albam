"""The catalog's weapons: which Em/wepNN.udas each character's gun is, as
seen in game (each weapon's texture pack painted a number and a colour,
07/12/2026), and the name an Export Character ARC of one starts from."""
from albam.engines.cie import chararc
from albam.engines.cie.chararc_ui import default_mod_stem

SEEN_IN_GAME = {
    "Em/wep02.udas": ("leon", "weapon.handgun"),
    "Em/wep04.udas": ("leon", "weapon.blacktail"),
    "Em/wep01.udas": ("leon", "weapon.punisher"),
    "Em/wep03.udas": ("leon", "weapon.red9"),
    "Em/wep05.udas": ("leon", "weapon.broken_butterfly"),
    "Em/wep11.udas": ("leon", "weapon.tmp"),
    "Em/wep07.udas": ("leon", "weapon.shotgun"),
    "Em/wep33.udas": ("leon", "weapon.riot_gun"),
    "Em/wep08.udas": ("leon", "weapon.striker"),
    "Em/wep16.udas": ("leon", "weapon.rifle"),
    "Em/wep10.udas": ("leon", "weapon.semi_auto_rifle"),
    "Em/wep14.udas": ("leon", "weapon.mine_thrower"),
    "Em/wep12.udas": ("leon", "weapon.chicago_typewriter"),
    "Em/wep38.udas": ("ada", "weapon.punisher"),
    "Em/wep39.udas": ("ada", "weapon.tmp"),
    "Em/wep40.udas": ("ada", "weapon.semi_auto_rifle"),
    "Em/wep48.udas": ("ada", "weapon.shotgun"),
    "Em/wep54.udas": ("ada", "weapon.blacktail"),
    "Em/wep50.udas": ("ada", "weapon.bowgun"),
    "Em/wep29.udas": ("hunk", "weapon.tmp"),
    "Em/wep28.udas": ("krauser", "weapon.bow"),
}


def test_every_weapon_seen_in_game_is_in_the_catalog():
    for rel, (char_id, target_id) in SEEN_IN_GAME.items():
        found_char, target = chararc.catalog_lookup(rel)
        assert (found_char, (target or {}).get("id")) == (char_id, target_id), rel
        assert target["status"] == "verified"
        assert target["contexts"] == [f"gameplay.{target_id}"]


def test_weapon_targets_leave_the_export_list_unfiltered():
    """No `packs`: the hands inside Ada's weapons draw her body pack, and a
    pack list would leave a texture of it exported with the gun behind."""
    for rel in SEEN_IN_GAME:
        assert "packs" not in chararc.catalog_lookup(rel)[1]


def test_a_weapon_mod_is_not_named_after_its_character():
    """'Leon mod' / Leon.arc would be the body mod's name - saving a gun
    over it."""
    _char, target = chararc.catalog_lookup("Em/wep02.udas")
    assert default_mod_stem("leon", target, "D:/BIO4/Em/wep02.udas.lfs") == "Leon handgun"
    _char, target = chararc.catalog_lookup("Em/wep05.udas")
    assert default_mod_stem("leon", target, "x/wep05.udas.lfs") == "Leon broken butterfly"
    _char, target = chararc.catalog_lookup("Em/pl00.udas")
    assert default_mod_stem("leon", target, "x/pl00.udas.lfs") == "Leon"
    assert default_mod_stem(None, None, "x/wep13.udas.lfs") == "Wep13"
