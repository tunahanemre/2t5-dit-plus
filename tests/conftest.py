import os
import sys
sys.path.insert(0, __import__('os').path.dirname(__import__('os').path.abspath(__file__)))
import testenv  # noqa: F401  the shared test environment (also used by the page scripts)
import sys, tempfile, shutil, time, json, threading, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from helpers import Imgs, FakeTelegram, SANDBOX
from dit import config, db, chain, notify, projects, volumes, role


try:
    import ascmhl  # noqa: F401
except ImportError:      # without it every job ends in `attention` (no MHL) and the whole suite fails in confusing ways
    pytest.exit("ascmhl is not installed in this Python (%s). Run the suite with the project venv: bin/test.sh" % sys.executable, returncode=2)

import signal


def pytest_sessionstart(session):
    """Detach the test images EARLIER runs left attached (owner gone, folder gone or older than 20 minutes, under 00-SANDBOX/_tmp only; plain detach, never -force)."""
    if os.environ.get("DIT_NO_IMAGE_SWEEP"):
        return
    try:
        from helpers import sweep_stale_images
        sweep_stale_images()
    except Exception:
        pass


def pytest_sessionfinish(session, exitstatus):
    """Whatever a failed or timed-out test left attached by this run is detached here (the atexit hook in helpers.py is the second net)."""
    try:
        from helpers import detach_all_live
        detach_all_live()
    except Exception:
        pass


def pytest_collection_modifyitems(items):
    """Every test that uses the `w` fixture attaches real disk images: mark it, so the fast suite is `-m "not needs_images"`."""
    for it in items:
        if "w" in getattr(it, "fixturenames", ()):
            it.add_marker(pytest.mark.needs_images)


@pytest.fixture(autouse=True)
def _volume_tripwire():
    """a test, or a server the test started, that reached a real volume or a real diskutil FAILS here with the tripwire's own message (dit/sysguard.py). The message is also in the server's
    log; the BaseException the tripwire raises cannot be swallowed by an `except Exception`, and a server thread that died of it is caught by this check."""
    from dit import sysguard
    sysguard.clear_tripwire_log()
    yield
    hits = sysguard.tripwire_log()
    if hits:
        sysguard.clear_tripwire_log()
        pytest.fail("volume tripwire hit %d time(s) during this test:\n%s" % (len(hits), "\n".join(hits[:5])), pytrace=False)


@pytest.fixture(autouse=True)
def _per_test_timeout(request):
    """One hung test must not stall a 20-minute run: fail it after DIT_TEST_TIMEOUT seconds (default 900; 0 = off). Main thread only."""
    limit = int(os.environ.get("DIT_TEST_TIMEOUT", "900"))
    if limit <= 0 or threading.current_thread() is not threading.main_thread():
        yield
        return

    def _boom(_sig, _frm):
        pytest.fail("test timed out after %d s (DIT_TEST_TIMEOUT)" % limit, pytrace=False)
    old = signal.signal(signal.SIGALRM, _boom)
    signal.alarm(limit)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


import resource
try:
    resource.setrlimit(resource.RLIMIT_NOFILE, (8192, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
except (ValueError, OSError):
    pass


class World:
    pass


@pytest.fixture
def w():
    os.makedirs(SANDBOX, exist_ok=True)
    root = tempfile.mkdtemp(prefix="t-", dir=SANDBOX)
    w = World()
    w.root = root
    w.imgs = Imgs(os.path.join(root, "img"))
    w.tg = FakeTelegram()
    config.DATA = os.path.join(root, "data")
    config.TELEGRAM_API = w.tg.url
    env = os.path.join(root, "dit-telegram.env")
    open(env, "w").write("DIT_TG_TOKEN=TESTTOKEN123\nDIT_TG_CHAT_ID=42\n")
    os.chmod(env, 0o600)
    config.SECRETS = env
    config.STATE_DIR = os.path.join(root, "state")
    role.reset_cache()
    from dit import node as _node
    _node.reset_cache()               # a test that made this process a dual-active node must not leak the slot into the next test
    role.seed("primary")
    config.ensure_dirs()
    db._path = None
    db._local = threading.local()
    db.init(os.path.join(config.DATA, "dit.db"))
    from dit import gaps
    gaps.reset()         # same project ids in every fresh database: drop the last test's cached gap report
    db.set_setting('warn_free_gb', 0)
    db.set_setting('reserve_gb', 0)        # the test drives are tiny images; the 1 GB reserve has its own tests
    db.set_setting('default_folder_template', 'legacy')   # the app starts new projects on the 2T5 folder structure; the older suites test the original layout (the builder has its own: tests/test_foldertree_*.py)
    db.set_setting('read_slates', False)     # the slate reader (ON by default in the app) has its own tests; the other e2e clips are testsrc patterns, not boards
    db.set_setting('make_proxies', False)    # the player-proxy / dailies worker runs inside every Hub: the older tests offload fake media and must not queue encodes
    db.set_setting('done_before_metadata', False)   # production marks a card 'safe' before its thumbnails and metadata are built (speed-4); the older e2e tests read metadata the moment the job is 'done', so they keep the older order. tests/test_b2_job_engine.py covers the new one.
    from dit import repl
    repl.prepare_for_role("primary", 1)          # the whole suite runs WITH the change-log triggers on the primary's write path
    w.hub = chain.Hub(volumes_dir=w.imgs.vols)
    w.hub.start()
    try:
        yield w
    finally:                                   # runs when the test failed or timed out too: the images are ALWAYS detached (a stop() that raises must not skip the detach)
        try:
            w.hub.stop()
            w.hub.watcher.join(6)
            w.hub.house.join(1)
            w.tg.stop()
        finally:
            w.imgs.cleanup()
            if os.environ.get("DIT_FD_LOG"):
                open(os.environ["DIT_FD_LOG"], "a").write("%d fds, %d threads after teardown\n" % (len(os.listdir("/dev/fd")), threading.active_count()))
            shutil.rmtree(root, ignore_errors=True)


def new_project(w, cams=(("Cam A", "Sony", "ILME-FX6", "4201234", "Ayse"),), name="2026-11-TEST-DIT"):
    pid = projects.create_project(name, "TEST")
    projects.set_active(pid)
    ids = {}
    for label, brand, model, serial, op in cams:
        ids[label] = projects.add_camera(pid, label, brand, model, serial, operator=op)
    w.pid, w.cams = pid, ids
    return pid


def drive(w, name, role, mb=96, fs="Journaled HFS+"):
    """Create + attach a backup drive image, prepare it (sentinel) and assign it as Copy A/B."""
    w.imgs.make(name, mb, fs)
    mp = w.imgs.attach(name)
    time.sleep(0.2)
    from helpers import wait_for
    wait_for(lambda: mp in w.hub.vols, 20, what="drive seen")
    w.hub.prepare_drive(mp)
    v = w.hub.vols[mp]
    assert v["kind"] == "drive", v
    projects.assign_drive(v["drive_id"], w.pid, role)
    return mp


def card(w, name, serial="4201234", clips=3, size_kb=300, mb=64, fill=True, seed=1):
    from helpers import fill_sony_card
    w.imgs.make(name, mb, "ExFAT")
    if fill:
        w.imgs.prefill(name, lambda mp: fill_sony_card(mp, serial, clips, size_kb, seed))
    return name


def plug(w, name):
    return w.imgs.attach(name)
