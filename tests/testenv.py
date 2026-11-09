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
os.environ.setdefault('DIT_FORMAT_SELFTEST', '0')      # the format self-test attaches a real image at every server start: tests that need it switch it on themselves (two nodes at once fought over its mount root)
