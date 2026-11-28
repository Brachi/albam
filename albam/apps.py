import os


def get_app_description(app_id):
    app_desc = None
    for stored_app_id, stored_app_desc, _, _ in APPS:
        if stored_app_id == app_id:
            app_desc = stored_app_desc
            break
    return app_desc


# The fourth element is the EnumProperty's numeric value, and Blender
# stores *that*, not the app id, in a saved .blend - scene.albam.vfs rows
# and every imported asset carry it. So a value belongs to its app for
# good: a new app is appended with a new number, never inserted, or every
# file saved by an earlier version silently comes back naming a different
# game.
#
# RE4UHD's "(experimental)" suffix flags it as less mature than the other
# apps here: its exporters are newer, less battle-tested, and more likely
# to need a follow-up fix after a mod comes back wrong.
APPS = [
    ("re0", "Resident Evil 0", "", 0),
    ("re1", "Resident Evil 1", "", 1),
    ("re5", "Resident Evil 5", "", 2),
    ("re6", "Resident Evil 6", "", 3),
    ("rev1", "Resident Evil: Revelations 1", "", 4),
    ("rev2", "Resident Evil: Revelations 2", "", 5),
    ("dd", "Dragon's Dogma", "", 11),
    ("dmc4", "Devil May Cry 4", "", 12),
    ("umvc3", "UMVC3", "", 13),
    ("re4uhd", "Resident Evil 4 UHD (experimental)", "", 14),
    ("reorc", "Resident Evil: ORC", "", 15),
    # Special Edition (2015) is not the 2008 game albam calls "dmc4": its .mod is
    # version 210 with the materials in a separate .mrl, its textures are 158/159,
    # and it reads a plain version 7 archive. One id cannot be both, since every
    # per-game table below would have to contradict itself.
    ("dmc4se", "Devil May Cry 4 Special Edition", "", 16),
]

REENGINE_APPS = [
    None,
    ("re2", "Resident Evil 2", "", 6),
    ("re2_non_rt", "Resident Evil 2 (dx11 non rt)", "", 7),
    ("re3", "Resident Evil 3", "", 8),
    ("re3_non_rt", "Resident Evil 3 (dx11 non rt)", "", 9),
    ("re8", "Resident Evil 8", "", 10),
]


if os.getenv("ALBAM_ENABLE_REEN"):
    APPS.extend(REENGINE_APPS)
