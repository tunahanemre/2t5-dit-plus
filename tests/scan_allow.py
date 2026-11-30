"""The ONE exemption of the no-delete scan for dit/syncplus.py (2026-11-09): cleanup() removes the service's own three runtime files (token, port, pid) from its own state folder.
Nothing else in syncplus.py may delete anything. The exemption is exact: the function must be, node for node, the reference below, and appdir() must be the reference below
(so the path is always built from the app's own folder). Any other shape, or any unlink elsewhere, leaves the source unchanged, and the scan then flags it."""
import ast
import textwrap

_CLEANUP = textwrap.dedent('''
    def cleanup():
        for n in ("sync-plus.token", "sync-plus.port", "sync-plus.pid"):
            try:
                os.unlink(appdir(n))
            except OSError:
                pass
''')
_APPDIR = textwrap.dedent('''
    def appdir(*a):
        return os.path.join(folder(), *a)
''')
# dit/playerplus.py (the standalone Player+ service) has the same one function with its own three runtime files; exempted exactly the same way (the scan did not know it yet)
_CLEANUP_PLAYER = textwrap.dedent('''
    def cleanup():
        for n in ("standalone.token", "standalone.port", "player-plus.pid"):
            try:
                os.unlink(appdir(n))
            except OSError:
                pass
''')
_DUMP_CLEANUP = ast.dump(ast.parse(_CLEANUP).body[0])
_DUMP_CLEANUP_PLAYER = ast.dump(ast.parse(_CLEANUP_PLAYER).body[0])
_DUMP_APPDIR = ast.dump(ast.parse(_APPDIR).body[0])


def without_the_syncplus_cleanup(src, _dump=None):
    """src of dit/syncplus.py -> src without the exempt function, or src unchanged when it is not exactly the reference (so the scan flags its unlink)."""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return src
    fns = lambda name: [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
    c, a = fns("cleanup"), fns("appdir")
    if len(c) != 1 or len(a) != 1 or ast.dump(c[0]) != (_dump or _DUMP_CLEANUP) or ast.dump(a[0]) != _DUMP_APPDIR:
        return src
    lines = src.splitlines()
    del lines[c[0].lineno - 1:c[0].end_lineno]
    return "\n".join(lines)


def without_the_playerplus_cleanup(src):
    """Same exact exemption for dit/playerplus.py: its cleanup() removes only its own token, port and pid files."""
    return without_the_syncplus_cleanup(src, _DUMP_CLEANUP_PLAYER)
