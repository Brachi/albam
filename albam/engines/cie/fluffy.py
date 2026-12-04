"""The game's original files while Fluffy Mod Manager has mods installed.

A Character ARC stores changes against the game's originals. Exported with a
Fluffy mod installed, the "original" read from the install is the mod
itself: new textures were numbered after the ones the installed mod had
added, every re-export stacked a copy more onto the packs (twice the size
and time after a few rounds), and the package only applied on top of that
one mod. Fluffy keeps the originals it overwrote in
<FMM>/Games/<game>/Backup/<path from the game root> and lists what it
installed in installed.ini, so export reads those instead.

Where Fluffy lives is learned from where packages are saved: an export into
<FMM>/Games/RE4/Mods records <FMM>/Games/RE4 in a small JSON file. bpy-free,
like chararc, so the background FMM builder resolves the same way.
"""
import json
import os

MARKER = "ModdedByFluffyModManager.txt"   # in the game root while mods are installed


def _config_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "albam", "re4uhd_fluffy.json")


def known_game_dirs():
    try:
        with open(_config_path(), encoding="utf-8") as f:
            return [d for d in json.load(f).get("game_dirs", []) if os.path.isdir(d)]
    except (OSError, ValueError, AttributeError):
        return []


def remember_mods_dir(mods_dir):
    """Record Fluffy's per-game folder if `mods_dir` is (inside) its Mods
    folder; returns that folder or None."""
    path = os.path.abspath(mods_dir)
    while True:
        if os.path.basename(path).lower() == "mods" and \
                os.path.isfile(os.path.join(os.path.dirname(path), "installed.ini")):
            game_dir = os.path.dirname(path)
            break
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    dirs = known_game_dirs()
    if os.path.normcase(game_dir) not in {os.path.normcase(d) for d in dirs}:
        dirs.insert(0, game_dir)
        try:
            os.makedirs(os.path.dirname(_config_path()), exist_ok=True)
            with open(_config_path(), "w", encoding="utf-8") as f:
                json.dump({"game_dirs": dirs}, f, indent=1)
        except OSError:
            pass
    return game_dir


def split_game_path(path):
    """(game root, path from it) for a file under a BIO4 folder, else (None, None)."""
    parts = os.path.abspath(path).split(os.sep)
    for i in range(len(parts) - 1, -1, -1):
        if parts[i].lower() == "bio4":
            return os.sep.join(parts[:i]), os.sep.join(parts[i:])
    return None, None


def _installed(game_dir):
    """(GameInstallPath, {installed paths, lowercased}) from installed.ini."""
    install, files = None, set()
    try:
        with open(os.path.join(game_dir, "installed.ini"), encoding="utf-8", errors="replace") as f:
            for line in f:
                key, _, value = line.strip().partition("=")
                if key == "GameInstallPath":
                    install = value
                elif key == "file":
                    files.add(os.path.normcase(value.replace("/", os.sep)))
    except OSError:
        pass
    return install, files


def mods_installed(path):
    root, _rel = split_game_path(path)
    return bool(root) and os.path.isfile(os.path.join(root, MARKER))


class UnknownFluffyFolder(Exception):
    pass


def original_file(path):
    """The original of install file `path`: Fluffy's backup copy if a mod
    installed through it replaced the file, else `path` itself.

    Raises UnknownFluffyFolder when mods are installed and no Fluffy folder
    known to albam manages this install - the file may be a mod's.
    """
    root, rel = split_game_path(path)
    if not root or not os.path.isfile(os.path.join(root, MARKER)):
        return path
    managed = False
    seen = []
    for game_dir in known_game_dirs():
        install, files = _installed(game_dir)
        seen.append(f"{game_dir} -> {install or 'installed.ini unreadable'}")
        backup = os.path.join(game_dir, "Backup", rel)
        if not install:
            # installed.ini missing or half-written (Fluffy rewrites it while
            # installing): its backup copy, if there is one, still is the original.
            if os.path.isfile(backup):
                return backup
            continue
        if _same_dir(install, root):
            managed = True
            if os.path.isfile(backup):
                return backup
            if os.path.normcase(rel) in files:
                # Installed by a mod and not backed up: a file the game never had.
                return None
    if not managed:
        raise UnknownFluffyFolder(
            f"Fluffy Mod Manager has mods installed in {root}, and albam does not know where "
            f"Fluffy keeps the original files (known Fluffy folders: {'; '.join(seen) or 'none'}). "
            f"Save the .arc into Fluffy's Games\\RE4\\Mods folder once (albam remembers it), "
            f"or uninstall the mods in Fluffy first.")
    return path


def _same_dir(a, b):
    def norm(p):
        return os.path.normcase(os.path.abspath(p.strip().strip('"'))).rstrip("\\/")
    return norm(a) == norm(b)
