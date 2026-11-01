"""Paths and settings. Everything lives on the machine's INTERNAL disk (no external drive needed to run)."""
from __future__ import annotations
import os, json, threading

HOME = os.path.expanduser("~")
DATA = os.environ.get("DIT_DATA") or os.path.join(HOME, "Library", "Application Support", "2T5-DIT")
VOLUMES = os.environ.get("DIT_VOLUMES", "/Volumes")
SECRETS = os.environ.get("DIT_TELEGRAM_ENV") or os.path.join(HOME, ".private-config", "dit-telegram.env")
TELEGRAM_API = os.environ.get("DIT_TELEGRAM_API", "https://api.telegram.org")
DRIVE_SENTINEL = ".2t5-dit-drive"
OTHER_SENTINELS = (".system-mount-sentinel", ".system-vault-id")      # STUDIO-SYS-01/STUDIO-SYS-04, STUDIO-VAULT-A
CARD_ID_FILE = ".2t5-card-id"
# macOS writes these to a mounted card; never hashed, never copied
SKIP_NAMES = {".Spotlight-V100", ".fseventsd", ".Trashes", ".TemporaryItems", ".DS_Store",
              ".DocumentRevisions-V100", ".apdisk", ".VolumeIcon.icns", ".metadata_never_index",
              ".metadata_never_index_unless_rootfs", ".com.apple.timemachine.donotpresent", CARD_ID_FILE}
SKIP_PREFIX = ("._",)
CHUNK = 4 * 1024 * 1024
DEFAULTS = {
    "algo": "xxh64",                 # xxh64 | xxh128
    "source_verify": True,           # re-read the card at the end and compare with the copy hash
    "mhl_official_check": True,      # re-validate the ascmhl history through the official library/CLI when small enough
    "mhl_check_max_gb": 20,
    "ro_remount": True,              # remount cards read-only on detection
    "write_streams_per_drive": 2,
    "free_margin": 0.05,
    "day_margin": 0.10,
    "min_free_block_gb": 5,
    "warn_free_gb": 15,
    "thumb_cap_gb": 5,
    "remote_actions": False,         # phone / mini may act, not only read
    "auto_open_day": True,
    "fps_standard": 25,
    "keep_awake": True,
    "assets_url": "https://mini.tailnet-example.ts.net:8450",   # 2T5 Assets over the tailnet (read-through cache; offline = cached list)
    "gear_refresh_min": 30,
}

def ensure_dirs():
    for d in ("", "reports", "thumbs", "logs", "index"):
        os.makedirs(os.path.join(DATA, d), exist_ok=True)

def path(*a):
    return os.path.join(DATA, *a)

_lock = threading.Lock()
def load_env_file(p):
    out = {}
    try:
        with open(p) as f:
            for ln in f:
                ln = ln.strip()
                if not ln or ln.startswith("#") or "=" not in ln:
                    continue
                k, v = ln.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out
