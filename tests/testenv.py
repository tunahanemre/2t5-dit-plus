"""The environment every test and every page script (tests/ui_*.py) runs in. Imported by conftest.py and helpers.py, so a page script that only imports helpers gets the same rig
(before this, a page script reached the server without them: 403 on privileged POSTs, disk-image drives ignored, the 1 GB reserve in the way)."""
import os
os.environ.setdefault('DIT_DRIVE_ASK', '0')      # the older suites attach cards and expect the pre-2026-11-08 automatic chain; tests/test_drive_ask_once.py switches 'drive_ask' on
os.environ.setdefault('DIT_ALLOW_DISK_IMAGES', '1')  # the rig attaches disk images as drives; the product ignores them by default (tests/test_b1_drive_identity.py turns this off)
os.environ.setdefault('DIT_PAGE_TOKEN', 'off')    # the page-token check on privileged POSTs has its own tests (test_b5_security); server subprocesses inherit this
os.environ.setdefault('DIT_NO_MACOS_NOTIFY', '1') # never pop a notification on the desk during tests
os.environ.setdefault('DIT_NO_GUI_OPEN', '1')      # never open Finder/windows on his screen during tests; server subprocesses inherit this
os.environ.setdefault('DIT_RESERVE_GB', '0')    # tiny test drives: the 1 GB reserve default has its own tests (test_r4_guard); server subprocesses inherit this
# The code's own defaults are EMPTY (a stranger's A001 card is a card). The older suites test the maintainer's drive rules, so they run with his values set the way his launch file sets them; tests/test_public_defaults.py checks the empty defaults in a clean subprocess.
os.environ.setdefault('DIT_EXCLUDED_UUIDS', '00000000-0000-0000-0000-000000000001')
os.environ.setdefault('DIT_EXCLUDED_VOLUMES', 'STUDIO-SYS-01,A001')
os.environ.setdefault('DIT_DRIVE_COPY_VOLUME', 'STUDIO-SYS-02')
os.environ.setdefault('DIT_OTHER_SENTINELS', '.system-mount-sentinel,.system-vault-id')       # the public build holds none of these names in code: his launch file sets them (see deploy/dit-maintainer.env)
os.environ.setdefault('DIT_NEVER_CARD_NAME_RE', r'^(STUDIO-.*|4TEX?\d+.*)$')
os.environ.setdefault('DIT_HOST_SUFFIXES', '.ts.net')
os.environ.setdefault('DIT_DOOR_VERB_ALIASES', 'studio_sys_02.unlock=drive_copy.unlock,studio_sys_02.lock=drive_copy.lock')
os.environ.setdefault('DIT_CLOUD_FOLDERS', 'modellibrary')
os.environ.setdefault('DIT_OFF_LIMITS_VOLUMES', 'A001')       # SYNC+ refuses these drives as a source (empty by default in the product)
os.environ.setdefault('DIT_SYSTEM_VOLUMES', 'STUDIO-SYS-02,STUDIO-SYS-03,STUDIO-SYS-04,STUDIO-VAULT-A,STUDIO-ARCHIVE-A,STUDIO-ARCHIVE-B,STUDIO-VAULT-B,ARCH05,ARCH09')
# Format a backup drive: the protected lists of dit/driveformat.py come from the launch file too (deploy/dit-maintainer.env); the suites run with his values
os.environ.setdefault('DIT_FORMAT_PROTECTED_RE', r'^(STUDIO-.*|STUDIO-ARCHIVE-.*|STUDIO-VAULT-.*|ARCH\d.*|A001.*)$')
os.environ.setdefault('DIT_FORMAT_PROTECTED_NAMES', 'STUDIO-SYS-01,STUDIO-SYS-02,STUDIO-SYS-03,STUDIO-SYS-04,STUDIO-VAULT-A,STUDIO-VAULT-B,STUDIO-ARCHIVE-A,STUDIO-ARCHIVE-B,ARCH05,ARCH09,A001')
os.environ.setdefault('DIT_FORMAT_PROTECTED_UUIDS', '00000000-0000-0000-0000-000000000001')
os.environ.setdefault('DIT_FORMAT_REQUIRED_EXCLUDED', 'STUDIO-SYS-01,A001')
os.environ.setdefault('DIT_FORMAT_REQUIRED_SYSTEM', 'STUDIO-SYS-03,STUDIO-SYS-04,STUDIO-VAULT-A,STUDIO-ARCHIVE-A,ARCH05,ARCH09')
# Headless Chromium on macOS reserves a 15 px gutter for `html{scrollbar-gutter:stable}` (ui/shell.css) even though it draws no scrollbar, so every 390 px check saw a 375 px page
# (343 vs 358, 375 vs 390: part 2). A phone and a Mac with a trackpad use OVERLAY scrollbars, which reserve nothing. The harness therefore emulates overlay scrollbars for every
# page script: one init script on every Playwright context, set DIT_TEST_CLASSIC_SCROLLBAR=1 to see the classic gutter instead. The app is not changed.
if not os.environ.get('DIT_TEST_CLASSIC_SCROLLBAR'):
    try:
        from playwright.sync_api import Browser as _PwBrowser
        _OVERLAY = "(()=>{const f=()=>{if(document.getElementById('__overlay_sb'))return;const s=document.createElement('style');s.id='__overlay_sb';s.textContent='html{scrollbar-gutter:auto !important}';(document.head||document.documentElement).appendChild(s)};if(document.documentElement)f();else document.addEventListener('DOMContentLoaded',f)})()"
        _orig_ctx, _orig_page = _PwBrowser.new_context, _PwBrowser.new_page

        def _new_context(self, *a, **k):
            c = _orig_ctx(self, *a, **k)
            if not os.environ.get('DIT_CLASSIC_SCROLLBARS'): c.add_init_script(_OVERLAY)      # tests/ui2_rig.py DIT_CLASSIC_SCROLLBARS=1 (ui_macs, ui_no_jumps, ui_wide...) test the classic 15 px bar ON PURPOSE: left alone
            return c

        def _new_page(self, *a, **k):
            pg = _orig_page(self, *a, **k)
            if not os.environ.get('DIT_CLASSIC_SCROLLBARS'): pg.context.add_init_script(_OVERLAY)
            return pg
        _PwBrowser.new_context, _PwBrowser.new_page = _new_context, _new_page
        # A page whose /api/state is MOCKED (page.route("**/api/state", ...)) must not use the server's push stream: since INSTANT (0977c6f) the page polls only every 30 s while the stream is alive,
        # and the stream never says "changed" for a mock, so a state the script changes is not seen for 30 s. Without EventSource the page polls every 1.5 s as before.
        from playwright.sync_api import Page as _PwPage
        _orig_route = _PwPage.route

        class _NoCond:
            """The page asks /api/state with If-None-Match (the server's ETag, INSTANT): a mock that does route.fetch().json() then got an empty 304. The mock gets a full answer."""
            def __init__(self, r): self._r = r
            def fetch(self, **k):
                h = dict(self._r.request.headers); h.pop("if-none-match", None); k["headers"] = h
                return self._r.fetch(**k)
            def __getattr__(self, n): return getattr(self._r, n)

        def _route(self, url, handler, *a, **k):
            if isinstance(url, str) and "api/state" in url and "stream" not in url:
                if not getattr(self, "_no_push", False):
                    self._no_push = True; self.context.add_init_script("delete window.EventSource")
                _h = handler
                handler = lambda route: _h(_NoCond(route))
            return _orig_route(self, url, handler, *a, **k)
        _PwPage.route = _route
    except Exception:       # no playwright in this python (pytest-only runs)
        pass
os.environ.setdefault('DIT_FORMAT_SELFTEST', '0')      # the format self-test attaches a real image at every server start: tests that need it switch it on themselves (two nodes at once fought over its mount root)
