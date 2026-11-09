"""The no-delete scan has ONE exemption in dit/syncplus.py (tests/scan_allow.py). It is exact: any other unlink there, or of any other path, still fails the scan."""
import os
import re

from scan_allow import without_the_syncplus_cleanup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BAD = re.compile(r"os\.remove|os\.unlink|rmtree|os\.rmdir|removedirs|os\.replace|shutil\.move|\.unlink\(|\.rmdir\(")
REAL = open(os.path.join(ROOT, "dit", "syncplus.py")).read()


def flagged(src):
    return bool(BAD.search(without_the_syncplus_cleanup(src)))


def test_the_real_file_passes_only_through_the_exemption():
    assert BAD.search(REAL), "the file no longer unlinks: drop the exemption"
    assert not flagged(REAL)


def test_an_unlink_anywhere_else_in_the_file_still_fails():
    assert flagged(REAL + "\n\ndef other(p):\n    os.unlink(p)\n")
    assert flagged(REAL.replace("def _write_private(path, data):", "def _write_private(path, data):\n    os.unlink(path)", 1))
    assert flagged(REAL + "\n\ndef x(p):\n    os.remove(p)\n")
    assert flagged(REAL + "\n\ndef y(p):\n    shutil.rmtree(p)\n")


def test_a_changed_cleanup_loses_the_exemption():
    i = REAL.index("def cleanup():")
    head, seg = REAL[:i], REAL[i:]                                                            # edits inside cleanup() only
    for old, new in (('"sync-plus.pid"', '"sync-plus.pid", "state.db"'),                      # one more file
                     ("os.unlink(appdir(n))", "os.unlink(n)"),                                # a path that does not come from the app's folder
                     ("os.unlink(appdir(n))", "os.unlink(os.path.expanduser('~/x'))"),
                     ("except OSError:\n            pass", "except OSError:\n            raise")):
        assert old in seg, old
        assert flagged(head + seg.replace(old, new, 1)), (old, new)
    assert flagged(REAL.replace("return os.path.join(folder(), *a)", "return os.path.join('/', *a)", 1))      # appdir built from somewhere else
    assert flagged(REAL.replace("def cleanup():", "def cleanup(extra=None):", 1))
    two = REAL + "\n\ndef cleanup():\n    pass\n"                                                 # a second cleanup() is not the reference either
    assert flagged(two)
