"""Paths and settings. Everything lives on the machine's INTERNAL disk (no external drive needed to run)."""
from __future__ import annotations
import os, json, threading

HOME = os.path.expanduser("~")
DATA = os.environ.get("DIT_DATA") or os.path.join(HOME, "Library", "Application Support", "2T5-DIT")
SYNC_ONLY = os.environ.get("DIT_SYNC_ONLY") == "1"          # 2T5 SYNC+'s private service: only /api/sp/*, no hub, no replication, no tailnet (dit/syncplus.py)
PLAYER_ONLY = os.environ.get("DIT_PLAYER_ONLY") == "1"      # 2T5 Player+'s private service: only /api/standalone/* (minus the Finder switch) and the two decoder installs, no hub, no replication, no tailnet (dit/playerplus.py)
STANDALONE_APP = os.environ.get("DIT_STANDALONE_APP") == "1"  # set by the standalone Player+ / Sync+ shells (never by DIT+ or its embedded companions): the full fence, own branding, own decoder folder
def _volumes_dir():
    """The folder the volume watcher lists. Production: /Volumes. TEST MODE (DIT_TEST_MODE=1): never the real /Volumes: a test that gave no private folder gets an EMPTY one, and
    a test that points it at the real /Volumes is stopped here (dit/sysguard.py)."""
    v = os.environ.get("DIT_VOLUMES")
    if os.environ.get("DIT_TEST_MODE") == "1":
        from . import sysguard
        if not v:
            return sysguard.private_volumes_default()
        if os.path.realpath(v) == "/Volumes":
            sysguard._violation("DIT_VOLUMES points at the real /Volumes")
        return v
    return v or "/Volumes"


VOLUMES = _volumes_dir()
STATE_DIR = os.environ.get("DIT_STATE_DIR") or os.path.join(HOME, "Library", "Application Support", "2T5-DIT-state")   # role.json: INTERNAL disk on every machine
PRIVATE_DIR = os.environ.get("DIT_PRIVATE_DIR") or os.path.join(STATE_DIR, "private")      # this studio's own values (one-time migrations, extra test folders): never in the code, never replicated, empty on a fresh install


def private_json(name, default=None):
    """The JSON file `<PRIVATE_DIR>/<name>.json`, or `default` when it is missing or unreadable (a fresh install has none: the code then does nothing studio-specific)."""
    try:
        with open(os.path.join(PRIVATE_DIR, name + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def private_lines(name):
    """The non-empty, non-comment lines of `<PRIVATE_DIR>/<name>.txt` ([] when the file is missing)."""
    try:
        with open(os.path.join(PRIVATE_DIR, name + ".txt"), encoding="utf-8") as f:
            return [x.strip() for x in f if x.strip() and not x.lstrip().startswith("#")]
    except OSError:
        return []


DATA_GUARD = os.environ.get("DIT_DATA_GUARD") or None      # mount root that must be proven (device != / AND sentinel) before DATA is touched (a standby Mac: the data volume)
PEER = os.environ.get("DIT_PEER") or None                  # the other machine's base URL (replication / fencing)
_SECRETS_HOME = os.path.join(HOME, "Library", "Application Support", "2T5-DIT", "secrets")      # the installer's own secrets folder (dit/installer.py paths()); a launch file may point elsewhere
REPL_TOKEN_FILE = os.environ.get("DIT_REPL_TOKEN_FILE") or os.path.join(_SECRETS_HOME, "dit-repl.env")
SECRETS = os.environ.get("DIT_TELEGRAM_ENV") or os.path.join(_SECRETS_HOME, "dit-telegram.env")
TELEGRAM_API = os.environ.get("DIT_TELEGRAM_API", "https://api.telegram.org")
DB_INTERNAL = False                                        # set at boot for the dual-active node role: its live database is on the internal disk even when DATA is on a guarded volume
DRIVE_SENTINEL = ".2t5-dit-drive"
OTHER_SENTINELS = tuple(x.strip() for x in os.environ.get("DIT_OTHER_SENTINELS", "").split(",") if x.strip())      # marker files of other volumes that mean "system volume" (empty on a stranger's Mac)
CARD_ID_FILE = ".2t5-card-id"
# Volumes by name, all from the launch file (empty on a stranger's Mac): the system volume is excluded ALWAYS (card and target); the boot disk too; one more drive can be OFF LIMITS: never a card, never a target, never probed or indexed.
# System volumes are never cards, only opt-in copy destinations; the Drive-copy volume is a live cloud mirror, role "D" (Drive copy), locked until the setting drive_copy_enabled is switched on.
EXCLUDED_UUIDS = tuple(x.upper() for x in os.environ.get("DIT_EXCLUDED_UUIDS", "").split(",") if x)      # the excluded volume's UUID: excluded whatever the volume is called
EXCLUDED_VOLUMES = tuple(x for x in os.environ.get("DIT_EXCLUDED_VOLUMES", "").split(",") if x)
DRIVE_COPY_VOLUME = os.environ.get("DIT_DRIVE_COPY_VOLUME", "")
OFF_LIMITS_VOLUMES = tuple(x.strip().lower() for x in os.environ.get("DIT_OFF_LIMITS_VOLUMES", "").split(",") if x.strip())      # SYNC+ never reads from these drives (empty on a stranger's Mac); every other drive is a read-only source
SYSTEM_VOLUMES = tuple(x for x in os.environ.get("DIT_SYSTEM_VOLUMES", "").split(",") if x)
SYSTEM_NAME_RE = os.environ.get("DIT_SYSTEM_NAME_RE", "")        # a name pattern for the studio's own system drives (regex, case-insensitive): never offered, never mounted from here. Empty = none
# A volume is a CARD only on positive evidence of a camera or recorder card layout at its ROOT. Never a card, whatever it holds: a name matching DIT_NEVER_CARD_NAME_RE (a launch-file
# regex for archive drives; empty = no name rule), and any volume carrying a .2t5- marker file (except our own card id).
NEVER_CARD_NAME_RE = os.environ.get("DIT_NEVER_CARD_NAME_RE", "").strip()
# Host-name endings (besides localhost and single-label names) the page and the keeper address accept: ".local" (Bonjour) and ".ts.net" (Tailscale MagicDNS) are built in,
# because tailnet names are the product's normal transport and carry no studio name; a launch file adds more (DIT_HOST_SUFFIXES, e.g. ".example.net").
HOST_SUFFIXES = tuple(dict.fromkeys((".local", ".ts.net") + tuple(x.strip().lower() if x.strip().startswith(".") else "." + x.strip().lower() for x in os.environ.get("DIT_HOST_SUFFIXES", "").split(",") if x.strip())))
# Folder names (lower case, under ~/Library/CloudStorage or anywhere) that are cloud mirrors and are never opened by ffprobe; a launch file adds its own. Google Drive itself is always refused.
CLOUD_FOLDER_NAMES = tuple(x.strip().lower() for x in os.environ.get("DIT_CLOUD_FOLDERS", "").split(",") if x.strip())
# A folder holding pinned wheels on a developer Mac (first-run probes look there before the app's own wheelhouse).
WHEELHOUSE = os.environ.get("DIT_WHEELHOUSE", "").strip()
def on_google_drive(path):
    """True when any folder of the path is a Google Drive mirror mount (Google names them after the account, under ~/Library/CloudStorage, or a symlink to one). Such a path is never written to or read in bulk."""
    return any(c.startswith("GoogleDrive") for c in str(path).split(os.sep))
def host_name_ok(h):
    """A NAME another machine may be reached by (the keeper address, a group member's address): localhost, a tailnet (MagicDNS) name, or an ending the launch file adds.
    Never a single-label name and never a bare .local name: those are anyone's to claim on a network. (Which Host a page request may carry is decided by server._host_ok, from this Mac's own names.)"""
    h = (h or "").strip().lower().rstrip(".")
    return bool(h) and (h == "localhost" or h.endswith(tuple(s for s in HOST_SUFFIXES if s != ".local")))
def never_card_name(*names):
    """True when any of the names matches the configured archive-drive pattern. No pattern = no name rule (never a match, unlike re.match('', x))."""
    import re
    return bool(NEVER_CARD_NAME_RE) and any(re.match(NEVER_CARD_NAME_RE, n, re.I) for n in names if n)
CARD_ROOT_MAX = 40                  # a card's root holds a handful of folders; a drive with more visible entries at the top is not read as a card
SOUND_CARD_DEPTH = 1                # a recorder card keeps its Broadcast WAVs in the root or one folder down (SOUND/, FOLDER01/, a dated folder), never three levels deep
def flag_fps():
    """The frame rate every clip is checked against when no project sets one: only if the Mac's launch file sets DIT_FPS_STANDARD. None = no check (a 24 fps shoot is not 'wrong')."""
    try:
        v = float(os.environ.get("DIT_FPS_STANDARD", "") or 0)
    except ValueError:
        v = 0
    return v or None


# macOS writes these to a mounted card; never hashed, never copied
SKIP_NAMES = {".Spotlight-V100", ".fseventsd", ".Trashes", ".TemporaryItems", ".DS_Store",
              ".DocumentRevisions-V100", ".apdisk", ".VolumeIcon.icns", ".metadata_never_index",
              ".metadata_never_index_unless_rootfs", ".com.apple.timemachine.donotpresent", CARD_ID_FILE}
SKIP_PREFIX = ("._",)
CHUNK = 4 * 1024 * 1024
# An install made before the gear source became opt-in keeps reading from where it already did (db.init saves this once, only when the gear
# list was already filled from it). A new install gets nothing.
LEGACY_ASSETS_URL = os.environ.get("DIT_ASSETS_URL", "").strip()      # the Mac's launch file names it (empty on any other install: nothing to keep)

DEFAULTS = {
    "algo": "xxh64",                 # xxh64 | xxh128 | md5 | sha1
    "source_verify": True,           # re-read the card at the end and compare with the copy hash
    "mhl_official_check": True,      # re-validate the ascmhl history through the official library/CLI when small enough
    "mhl_check_max_gb": 20,
    "sponsors_live": False,          # the Donate link (About panel) shows only when this is true: set it once GitHub Sponsors is approved (the website has the same switch, SPONSORS_LIVE)
    "nudge_on": True,                # the occasional "visit our website or support the work" message (ui/nudge.js); Settings > System switches it off. Per Mac
    "nudge_state": {},               # {"days":[YYYY-MM-DD of use, newest last], "shown": ms of the last showing, "snooze": ms before which it stays quiet}; written by the page, per Mac (settings are not replicated)
    "ro_remount": True,              # remount cards read-only on detection
    "drive_ask": os.environ.get("DIT_DRIVE_ASK", "1") != "0",              # every drive seen for the first time on this Mac asks once (dit/choice.py); False = the pre-2026-11-08 behaviour (tests only)
    "card_start": "ask",             # a remembered card: "auto" starts copying at insert, "ask" waits for "Copy this card". Per Mac; 'auto' is seeded on a Mac that already has history
    "write_streams_per_drive": 2,
    "free_margin": 0.05,
    "reserve_gb": float(os.environ.get("DIT_RESERVE_GB", "1.0")),               # a copy must leave at least this much free on each destination ("Free After Copy"); reserve_gb_by_role overrides per copy
    "allow_partial": True,           # a card where some files were offloaded before may continue with only the new ones (False: the job is blocked and says so)
    "reserve_gb_by_role": {},        # {"A": 2.0, "B": 0.5}: per-copy override of reserve_gb
    "dest_template": "",             # DEPRECATED (2026-11-09, folder structure builder): the original layout's wildcard template; each project keeps its own frozen copy (legacy_tpl_by_project). Empty = the original layout (dit/wildcards.py)
    "default_folder_template": "2T5",   # the folder structure a NEW project starts from: '2T5' (built in), the name of a saved template, or 'legacy' (the original layout)
    "legacy_tpl_by_project": {},     # {project id: the destination template the project started with}, frozen once at upgrade (per Mac, never edited by hand)
    "exif_extra": True,              # read exposure / camera fields (ASA, F-stop, shutter angle, white balance, look ...) with exiftool when it is installed
    "export_folder": "",             # the folder the last user-run export used (remembered)
    "allow_duplicates": True,        # False: files already offloaded (same card, name, size, time) in an earlier verified job are not copied again
    "day_margin": 0.10,
    "min_free_block_gb": 5,
    "warn_free_gb": 15,
    "thumb_cap_gb": 5,
    "clearance_last_signer": "",     # card safety: remembered name 1 on this Mac (not replicated)
    "day_close_requires_clearance": False,   # true: closing a day with cards not cleared to format takes the "close anyway" path
    "gap_alert_after_min": 20,       # minutes an unexplained gap stays open before the info alert
    "clearance_verify_max_hours": 24,        # a copy last fully verified longer ago than this is a warning in the clearance panel
    "decode_budget_min": 10,         # per-job minutes for the offload-time decode; the rest continues on the idle worker
    "remote_actions": False,         # a PAIRED phone may act (dit/phone.py), not only read. Never "any device on the tailnet" any more (2026-11-19). Per Mac
    "phone_lan": False,              # "Phone on this network": a third listener on this Mac's own private (Wi-Fi / hotspot) address, off by default, read-only until a phone is paired. Per Mac, owner only
    "phone_stale_hours": 6,          # a failed, cancelled or abandoned job may be taken off the phone's list only after this many hours without activity. Per Mac, owner only
    "phone_start_over": False,       # the phone's "Start over" (abandon a stopped job, copy the card again into a new folder): built, off until the owner says yes. Per Mac, owner only
    "tailnet_media": False,          # other devices on the tailnet may play footage, frames and sound from this Mac (off: they see the lists and thumbnails only)
    "auto_open_day": True,
    "fps_standard": 25,              # only the fallback for timeline maths when a clip has no rate. It does NOT flag clips: a clip is checked against a frame rate the project, day or camera set (Expected settings) or DIT_FPS_STANDARD
    "keep_awake": True,
    "drive_format_enabled": True,    # Format a backup drive (dit/driveformat.py): off = the Drives tab shows no Format and every route refuses. Never a card.
    "telegram_mode": "important",    # "Telegram: completions and failures only (default) / everything" (2026-11-10). Every alert is in the app's bell either way; see dit/notify.py tg_tier()
    "card_format_allowed": False,  # "Allow formatting camera cards in the app". OFF = a card is never formatted. Window only, never an agent, never the tailnet.
    "format_countdown_s": 5,         # the server-timed countdown between "arm" and "run"; the server floor is 5 s and cannot be lowered

    "assets_url": os.environ.get("DIT_ASSETS_URL", "").strip(),   # empty = no gear source: nothing is fetched or sent and the Gear card is hidden. The maintainer's Macs set DIT_ASSETS_URL in their launch file
    "gear_refresh_min": 30,
    "system_volume_folder": "",   # RETIRED: the project folder is at the drive root; nothing reads this any more
    "report_header": {},                       # {"production","company","director","producer","contact","logos":[file paths]}
    "report_layouts": {},                      # extra named column layouts {"name": ["Clip","Duration",...]}
    "report_presets": {},                      # extra report presets {"name": {"kinds":["thumbs","clips","volume","card"],"layout":..,"formats":[..]}}
    "report_preset": "Auto per card",          # the preset run automatically for every finished card
    "thumb_mode": "fpl",                       # fpl = first / poster (middle) / last, p105090 = 10 / 50 / 90 %
    "group_rotate": False,                     # True: the keeper rotates the group keys every group_rotate_days (OFF = nothing rotates, keys never expire; revoke still works and rotates)
    "group_rotate_days": 30,
    "read_slates": True,                       # after a clip is verified, look for a clapperboard in its first and last 10 s and fill EMPTY scene / shot / take from it (dit/slatereader.py)
    "slate_agent_fill": True,                  # connected AI agents (the dit agent, through the door) may fill the scene / shot / take / roll / camera the reader could not read (dit/slateagent.py); per Mac, like read_slates
    "slate_ai_provider": "none",               # which AI reads unreadable slates: none | claude | gemini | openai | local. Per Mac, never synced. "none" = nothing is sent anywhere (dit/slateai.py)
    "slate_ai_mode": "cli",                    # cli (the vendor's own command line tool, logged in) | api_key (the API; the key is in the macOS Keychain only)
    "slate_ai_model": "",                      # "" = a vision-capable default of the provider
    "slate_ai_base_url": "http://127.0.0.1:11434/v1",   # provider "local" only: an OpenAI-compatible server (Ollama, LM Studio ...)
    "write_limits": {},                    # {"drive name or role": MB/s}: a per-volume write/read-back ceiling (empty = none)
    "read_limits": {},                         # {"volume name or 'src' or role": MB/s}: a per-volume READ ceiling (the card during the copy, a destination during read-back)
    "copy_flush": "batched",                   # per_file | batched. batched: plain fsync per file, ONE drive flush (F_FULLFSYNC) per destination before the read-back and after the renames (dit/flush.py); per_file = the old flush after every file
    "stall_secs": 120,                        # careful reading: a source read that gives nothing for this long is given up (file skipped once, logged)
    "settle_secs": 30,                         # careful reading: pause after a skipped file so a sick device can settle (no endless retries, no USB reset storms)
    "sync_sound": True,                        # match sound files to video clips by themselves (timecode, slate, waveform); one Settings toggle "Sync sound"
    "media_mode": "raw",                       # Sync lanes + exports: which media the lane player plays and the exports link to: "raw" (default) | "dailies" (a clip without usable dailies falls back to RAW). One value, shared by DIT+ and SYNC+
    "sync_multicam": True,                   # group cameras that shot the same take (dit/multicam.py); OFF = no groups are made, hand groups stay
    "timecode_mode": "jammed",                 # what the production did with timecode: jammed (free-run, jammed to the recorder) | record-run | hour-per-roll | none. Timecode health is judged only against it
    "project_sample_rate": 48000,              # a sound file at another rate gets a QC chip
    "ui_order": {},                            # LEGACY order of the page sections (before ui_layout): only the starting point of a person who has no ui_layout entry yet. Per Mac (the settings table is not replicated)
    "ui_layout": {},                           # {macOS user: {rail: [tab ids], sections: {page: [section ids]}}}: the layout each person keeps on THIS Mac (ui/layoutstore.js). Per Mac and per user, never replicated
    "make_proxies": True,                     # the player proxy (one browser-playable H.264 per take) is made by itself after an offload; OFF = only on request
    "auto_dailies_preset": "",                # a proxy / dailies preset id that runs by itself after every offload; empty = OFF (the player proxy above is separate and stays automatic)
    "queue_parallel": 1,                      # encodes at the same time on this Mac (1, or 2 when the drives allow); offloads always have priority
    "queue_hold": False,                      # Stop all: nothing in the queue starts until Resume
    "queue_paused": False,                    # Pause all: running encodes are suspended, nothing new starts
    "proxy_presets": {},                      # custom proxy / dailies presets {id: preset}
    "show_lut_id": "",                        # the project's show LUT (an uploaded .cube) used by dailies with lut source "show"
    # Object finder (dit/locate*.py, spec 2026-11-10). Per Mac, never synced. Studio paths are never defaults: the model folder and the Python stay empty until the user chooses them.
    "locate_on": False,                 # off until a model is found and the user switches it on
    "locate_labels": "full",            # full | standard | basic | custom (dit/locate_vocab.py)
    "locate_groups": [],                # custom: the ticked groups A-G
    "locate_phrases": [],               # custom: the user's own phrases
    "locate_every_s": 1.0,              # seconds between analyzed frames (0.5 to 600)
    "locate_dedupe": True,              # skip a frame that looks like the last analyzed one
    "locate_schedule": "any",           # any (default) | hours | manual
    "locate_hours": [],                 # [{"from":"HH:MM","to":"HH:MM","days":"all" or ["mon",...]}] (hours mode)
    "locate_model_dir": "",             # the model folder (owner-only)
    "braw_runtime_dir": "",             # "Use a newer Blackmagic RAW from...": a folder that holds BlackmagicRawAPI.framework (one of the detected copies, dit/decoders.py braw_runtimes); empty = the copy bundled in the app. Owner only
    "locate_worker_python": "",         # interpreter with torch, transformers, Pillow (owner-only; empty = off)
    "locate_worker_cmd": [],            # TEST ONLY: a command that replaces the worker (owner-only)
    "locate_min_avail_gb": 12,          # memory needed to LOAD the model (measured peak of the model about 11 GB on a 24 GB Mac, plus 1)
    "locate_keep_avail_gb": 1.5,        # memory needed to KEEP it loaded
    "locate_idle_unload_min": 3,        # the worker leaves memory this long after its last prompt, so another program can have the model
    "locate_retry_max": 3,
    "locate_prompt_timeout_s": 120,     # one prompt takes 4.5-5 s (wave-0): a prompt silent this long is a failure (the worker restarts); a prompt over locate_slow_prompt_s is logged
    "locate_slow_prompt_s": 20,
    "locate_recycle_prompts": 120,      # the model worker is restarted after this many prompts ... (wave-0: its memory grows from 10.5 GB to about 18 GB over long varied runs)
    "locate_recycle_gb": 14,            # ... or when its physical footprint passes this many GB (checked every 10 prompts)
    "locate_max_new_tokens": 384,
    "locate_max_gap_s": 10,             # a frame is analyzed at least this often, whatever the near-duplicate test says
    "locate_max_frames_clip": 900,
    "locate_report_min_cov": 80,        # a report prints the "partial" banner below this coverage (percent)
    "locate_summary": True,
    "locate_report_refresh": True,
    "locate_stale_hours": 6,
    "locate_breaker_n": 10,
    "drive_copy_enabled": False,            # role D "Drive copy" (the DIT_DRIVE_COPY_VOLUME volume, if one is set): built, LOCKED until its owner switches it on
}

def ensure_dirs():
    """Create the data folders. With a DATA_GUARD (data on an external volume) every folder is made one level at a time BELOW the proven
    mount root, never with a bare makedirs: an unmounted mount point is a plain folder on the boot disk."""
    if DATA_GUARD:
        from . import guard
        why = guard.prove_data(DATA_GUARD)
        if why:
            raise OSError("data volume %s not usable: %s" % (DATA_GUARD, why))
        rel = os.path.relpath(DATA, DATA_GUARD)
        if rel.startswith(".."):
            raise OSError("DATA %s is outside the guarded volume %s" % (DATA, DATA_GUARD))
        for d in ("", "reports", "thumbs", "logs", "index"):
            guard.safe_mkdirs(DATA_GUARD, (rel + "/" + d).strip("/"))
        return
    for d in ("", "reports", "thumbs", "logs", "index"):
        os.makedirs(os.path.join(DATA, d), exist_ok=True)

def makedirs(p):
    """os.makedirs that cannot create a path on the boot disk when the guarded data volume has gone away."""
    if os.path.isdir(p):
        return
    if DATA_GUARD and os.path.abspath(p).startswith(os.path.abspath(DATA_GUARD) + os.sep):
        from . import guard
        why = guard.prove_data(DATA_GUARD)
        if why:
            raise OSError("data volume %s not usable: %s" % (DATA_GUARD, why))
        guard.safe_mkdirs(DATA_GUARD, os.path.relpath(p, DATA_GUARD))
        return
    os.makedirs(p, exist_ok=True)

def path(*a):
    return os.path.join(DATA, *a)

def db_path():
    """Where the LIVE database file is. It is always on this Mac's INTERNAL disk: with a guarded data volume (a standby whose DATA is on a guarded volume) it is
    `<STATE_DIR>/dit.db`, otherwise `<DATA>/dit.db` (DATA is internal already). DIT_DB_PATH overrides. the data volume then holds only the batched home copy
    (dit/homecopy.py)."""
    if os.environ.get("DIT_DB_PATH"):
        return os.environ["DIT_DB_PATH"]
    if DATA_GUARD and DB_INTERNAL:
        return os.path.join(STATE_DIR, "dit.db")
    return os.path.join(DATA, "dit.db")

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
