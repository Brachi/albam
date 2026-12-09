"""Command line for R4CA packages - runs without Blender (no bpy).

    python chararc_cli.py fmm <package.arc> <BIO4 dir> <out mod dir> <log> [screenshot]
    python chararc_cli.py info <package.arc>

Used by the Export Character ARC operator to build large Fluffy Mod Manager
mods (cutscene packages touch ~140 archives) in a separate process, and
usable on its own. Progress and the result go to <log>.
"""
import os
import sys
import time
import types


def _bootstrap():
    """Make albam.engines.cie importable without running albam/__init__.py,
    which needs bpy - the same stub-package approach the research tools use."""
    here = os.path.dirname(os.path.abspath(__file__))
    albam_dir = os.path.dirname(os.path.dirname(here))
    # Run as a script, this file's folder is sys.path[0] - and engines/cie
    # holds an fs.py that would shadow the `fs` (PyFilesystem2) package the
    # engine itself imports.
    own = os.path.normcase(here)
    sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p or ".")) != own]
    for name, path in (("albam", albam_dir), ("albam.lib", os.path.join(albam_dir, "lib")),
                       ("albam.engines", os.path.join(albam_dir, "engines")),
                       ("albam.engines.cie", here),
                       ("albam.engines.cie.structs", os.path.join(here, "structs"))):
        if name not in sys.modules:
            module = types.ModuleType(name)
            module.__path__ = [path]
            sys.modules[name] = module
    # registry.py is imported by archive.py; it has no bpy dependency.


def _log(path, message):
    with open(path, "a", encoding="utf-8") as f:
        f.write(time.strftime("%H:%M:%S ") + message + "\n")


def cmd_fmm(arc_path, bio4, out_dir, log, screenshot=None):
    from albam.engines.cie import chararc
    os.makedirs(os.path.dirname(os.path.abspath(log)), exist_ok=True)
    open(log, "w").close()
    try:
        _log(log, f"reading {arc_path}")
        arc = chararc.read_arc(open(arc_path, "rb").read())
        game = chararc.GameFiles(bio4)
        _log(log, f"baking {len(arc.bindings)} changes")
        report = chararc.bake([arc], game)
        for note in chararc.fit_texture_budget(report.outputs, game):
            _log(log, note)
        from albam.engines.cie.case_models import fit_case_budget
        for note in fit_case_budget(report.outputs, game):
            _log(log, note)
        _log(log, f"writing {len(report.outputs)} files to {out_dir}")
        # The operator's "Compress for release" choice (stored = fast test build).
        compress = os.environ.get("ALBAM_FMM_COMPRESS", "1") != "0"
        chararc.write_fmm_mod(report.outputs, game, arc.meta, out_dir, screenshot_path=screenshot,
                              compress=compress,
                              progress=lambda i, n, rel: _log(log, f"  {i}/{n} {rel}"))
        _log(log, "DONE - copy the mod folder into Fluffy Mod Manager's Games\\RE4\\Mods")
    except Exception as exc:  # reported in the log the user is pointed at
        _log(log, f"FAILED: {exc!r}")
        raise


def cmd_info(arc_path):
    from albam.engines.cie import chararc
    arc = chararc.read_arc(open(arc_path, "rb").read())
    m = arc.manifest()
    print(f"{m.get('name')} v{m.get('version')} by {m.get('author')}: {len(arc.bindings)} changes, "
          f"contexts {m['contexts_covered']}")


if __name__ == "__main__":
    _bootstrap()
    if sys.argv[1] == "fmm":
        cmd_fmm(*sys.argv[2:7])
    elif sys.argv[1] == "lfs-cache":
        from albam.engines.cie import lfs_cache
        for path in sys.argv[2:]:
            lfs_cache.payload(path)
    elif sys.argv[1] == "lfs-compress":       # <payload file> <.lfs out>, see chararc.compress_lfs_files
        from albam.engines.cie.lfs_decompress import xcompress_compress_re4hd
        with open(sys.argv[2], "rb") as f:
            data = xcompress_compress_re4hd(f.read())
        with open(sys.argv[3] + ".tmp", "wb") as f:
            f.write(data)
        os.replace(sys.argv[3] + ".tmp", sys.argv[3])
    elif sys.argv[1] == "info":
        cmd_info(sys.argv[2])
    else:
        sys.exit(__doc__)
