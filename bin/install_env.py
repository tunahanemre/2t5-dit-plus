#!/usr/bin/env python3
"""Helper for bin/install.sh: carry the installed launchd plist's DIT_* environment over to the new plist.

  install_env.py port  PLIST            print DIT_PORT of the installed plist (nothing when absent / unreadable)
  install_env.py get   PLIST KEY        print one EnvironmentVariables value of the installed plist
  install_env.py merge PLIST OUTFILE    write the <key>/<string> XML for the new plist to OUTFILE, print the kept / overridden / new table

Rules: every DIT_* key of the installed plist is KEPT (except DIT_PORT, which the template carries); a key the calling shell
sets (SHELL_KEYS) OVERRIDES the installed value; a shell key the plist lacks is NEW. Values of secret-looking keys are never printed.
Stdlib only; reads the plist, never writes it.
"""
import os
import plistlib
import re
import sys
from xml.sax.saxutils import escape

# keys the calling shell may set (the maintainer env file is sourced by install.sh, so its values arrive here too)
SHELL_KEYS = ["DIT_ROLE", "DIT_PEER", "DIT_SELF_URL", "DIT_DATA", "DIT_DATA_GUARD", "DIT_SLOT", "DIT_NODE_RECOVERING", "DIT_NODE_NAME", "DIT_PEERS",
              "DIT_SYSTEM_VOLUMES", "DIT_EXCLUDED_VOLUMES", "DIT_EXCLUDED_UUIDS", "DIT_DRIVE_COPY_VOLUME", "DIT_ASSETS_URL", "DIT_EXTRA_PATHS",
              "DIT_REPORT_COMPANY", "DIT_FPS_STANDARD", "DIT_CLAUDE",
              # public-build keys (2026-11-09): everything that names the studio's own drives, hosts and folders comes from the maintainer env file
              "DIT_OFF_LIMITS_VOLUMES", "DIT_OTHER_SENTINELS", "DIT_NEVER_CARD_NAME_RE", "DIT_HOST_SUFFIXES", "DIT_CLOUD_FOLDERS", "DIT_WHEELHOUSE",
              "DIT_TELEGRAM_ENV", "DIT_REPL_TOKEN_FILE", "DIT_DECODERS_DIR", "DIT_DOOR_VERB_ALIASES",
              # Format a backup drive: the protected-drive lists of dit/driveformat.py
              "DIT_FORMAT_PROTECTED_RE", "DIT_FORMAT_PROTECTED_NAMES", "DIT_FORMAT_PROTECTED_UUIDS", "DIT_FORMAT_PROTECTED_SERIALS", "DIT_FORMAT_REQUIRED_EXCLUDED", "DIT_FORMAT_REQUIRED_SYSTEM"]
TEMPLATE_KEYS = {"DIT_PORT"}          # already in launchd/*.plist.template
_SECRET_KEY = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE|APIKEY|API_KEY|_KEY$|UUID", re.I)
_SECRET_VAL = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|\b[0-9a-fA-F]{24,}\b|\b[A-Za-z0-9_\-]{32,}\b")


def installed_env(path):
    """EnvironmentVariables of the installed plist as {str: str}; {} when missing or unreadable (a warning goes to stderr)."""
    try:
        with open(path, "rb") as f:
            d = plistlib.load(f)
        env = d.get("EnvironmentVariables") or {}
        return {str(k): str(v) for k, v in env.items()}
    except FileNotFoundError:
        return {}
    except Exception as e:
        sys.stderr.write("warning: the installed plist could not be read (%s); its environment cannot be carried over\n" % type(e).__name__)
        return {}


def is_secret(key, value):
    return bool(_SECRET_KEY.search(key) or _SECRET_VAL.search(value) or "@" in value)


def shown(key, value):
    if is_secret(key, value):
        return "(hidden)"
    return value if len(value) <= 60 else value[:57] + "..."


def maintainer_keys(path):
    """Key NAMES (never values) of a maintainer env file: KEY=value lines, `export KEY=value` too. [] when missing / unreadable."""
    keys = []
    try:
        with open(path) as f:
            for line in f:
                m = re.match(r"\s*(?:export\s+)?(DIT_[A-Z0-9_]+)=", line)
                if m and m.group(1) not in keys:
                    keys.append(m.group(1))
    except OSError:
        pass
    return keys


def merge(plist_path, out_path):
    old = {k: v for k, v in installed_env(plist_path).items() if k.startswith("DIT_") and k not in TEMPLATE_KEYS}
    new = {}
    status = {}
    for k, v in old.items():
        new[k] = v
        status[k] = "kept"
    # every key the maintainer env file defines is carried too (a key added to the file later needs no change here); install.sh sources the file, so the values are in the environment
    extra = [k for k in maintainer_keys(os.environ.get("DIT_MAINTAINER_ENV", "")) if k not in SHELL_KEYS and k not in TEMPLATE_KEYS]
    for k in SHELL_KEYS + extra:
        v = os.environ.get(k, "")
        if not v:
            continue
        if k in old:
            if old[k] != v:
                status[k] = "overridden"
            new[k] = v
        else:
            new[k] = v
            status[k] = "new"
    xml = "".join("        <key>%s</key>\n        <string>%s</string>\n" % (escape(k), escape(new[k])) for k in sorted(new))
    with open(out_path, "w") as f:
        f.write(xml)
    print("%-26s %-11s %s" % ("key", "status", "value"))
    for k in sorted(new):
        print("%-26s %-11s %s" % (k, status[k], shown(k, new[k])))
    if not new:
        print("(no DIT_* keys in the installed plist or the calling shell)")


def snapshot(dest, data, state_dir, secrets_dirs):
    """Restore point taken BEFORE the new code runs: a WAL-safe copy of every live dit.db (sqlite backup API: consistent while the service runs), plus settings*.json / role.json
    and the secrets folders, into DEST (a new dated folder on the internal disk). Nothing is deleted or modified at the source. Prints paths, never contents. Returns the number of
    items copied; raises on a database that cannot be copied (the installer then refuses)."""
    import shutil
    import sqlite3
    copied = 0
    seen = set()
    for base in (state_dir, data):
        p = os.path.join(base, "dit.db") if base else ""
        if p and os.path.isfile(p) and os.path.realpath(p) not in seen and os.path.getsize(p) > 0:
            seen.add(os.path.realpath(p))
            os.makedirs(dest, exist_ok=True)
            out = os.path.join(dest, "dit.db" if not copied else "dit.db.%d" % copied)
            src = sqlite3.connect("file:%s?mode=ro" % p.replace("?", "%3f"), uri=True, timeout=30)
            try:
                dst = sqlite3.connect(out)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            os.chmod(out, 0o600)
            print("  database  %s -> %s" % (p, out))
            copied += 1
    for base in (data, state_dir):
        if not base or not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            if (name.startswith("settings") and name.endswith(".json")) or name == "role.json":
                os.makedirs(dest, exist_ok=True)
                tag = "state-" if base == state_dir and base != data else ""
                shutil.copy2(os.path.join(base, name), os.path.join(dest, tag + name))
                print("  file      %s" % os.path.join(base, name))
                copied += 1
    for sd in secrets_dirs:
        if sd and os.path.isdir(sd):
            os.makedirs(dest, exist_ok=True)
            out = os.path.join(dest, "secrets-" + os.path.basename(sd.rstrip("/")).lstrip(".") )
            shutil.copytree(sd, out, dirs_exist_ok=True)
            os.chmod(out, 0o700)
            print("  secrets   %s (contents not shown)" % sd)
            copied += 1
    if copied:
        os.chmod(dest, 0o700)
    return copied


def main(argv):
    if len(argv) >= 6 and argv[1] == "snapshot":
        n = snapshot(argv[2], argv[3], argv[4], argv[5:])
        print("snapshot: %d item(s)" % n if n else "snapshot: nothing to copy (first install)")
    elif len(argv) >= 3 and argv[1] == "port":
        print(installed_env(argv[2]).get("DIT_PORT", ""))
    elif len(argv) >= 4 and argv[1] == "get":
        print(installed_env(argv[2]).get(argv[3], ""))
    elif len(argv) >= 4 and argv[1] == "merge":
        merge(argv[2], argv[3])
    else:
        sys.stderr.write(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
