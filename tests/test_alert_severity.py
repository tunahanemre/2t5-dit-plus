"""Alert severity: only a real error or failure is level 'bad' (red in the app).
Reads every notify.alert(...) call in dit/ and server.py with ast (no app, no database) and pins the level of each kind."""
import ast, glob, os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def server_levels():
    """kind -> set of literal levels it is raised with (an if/else level contributes both; no level= means notify.alert's default, 'warn')."""
    out = {}
    for f in glob.glob(os.path.join(ROOT, "dit", "*.py")) + [os.path.join(ROOT, "server.py")]:
        for n in ast.walk(ast.parse(open(f).read())):
            if not (isinstance(n, ast.Call) and (getattr(n.func, "attr", None) == "alert" or getattr(n.func, "id", None) == "alert") and n.args):
                continue
            a0 = n.args[0]
            kinds = [a0.value] if isinstance(a0, ast.Constant) else [x.value for x in getattr(a0, "body", None) and (a0.body, a0.orelse) or () if isinstance(x, ast.Constant)]
            lv = {"warn"}
            for k in n.keywords:
                if k.arg == "level":
                    lv = {k.value.value} if isinstance(k.value, ast.Constant) else {x.value for x in ast.walk(k.value) if isinstance(x, ast.Constant) and x.value in ("ok", "info", "warn", "bad")}
            for k in kinds:
                out.setdefault(k, set()).update(lv)
    return out


# waiting, a choice for the person, or a state the app resolves by itself: never an error
NEVER_BAD = {"card_waiting": "info", "no_drive": "warn", "not_primary": "warn", "verify_method_changed": "warn", "new_drive": "info", "unclassified": "info",
             "drive_other_project": "info", "settings_check": "info", "ro_failed": "info", "meta_failed": "info", "safe": None, "day_summary": None}
# real errors and failures: these stay red
MUST_BE_BAD = ["copy_error", "verification_failed", "card_halted", "blocked", "source_mismatch", "one_copy", "mhl_failed", "done_job_incomplete", "internal_full", "tree_failed", "decode_failed", "clearance_invalid"]


def test_non_error_kinds_are_never_level_bad():
    lv = server_levels()
    for kind, want in NEVER_BAD.items():
        assert kind in lv, kind
        assert "bad" not in lv[kind], (kind, lv[kind])
        if want:
            assert lv[kind] == {want}, (kind, lv[kind])


def test_real_failures_stay_level_bad():
    lv = server_levels()
    for kind in MUST_BE_BAD:
        assert "bad" in lv[kind], (kind, lv.get(kind))
