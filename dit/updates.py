"""Daily "is there a newer version" check against the GitHub Releases API.  NEW MODULE, NOT WIRED (see packaging/WIRING.md).

Properties, all tested in tests/test_installer_modules.py:
  * one GET of  https://api.github.com/repos/<owner>/<repo>/releases/latest  at most once per 24 hours, with a 3 second timeout;
  * every error (offline, DNS, rate limit, bad JSON, no release yet) is swallowed: it can never delay a card, block the page or raise an alert;
  * opt-out: setting `update_check` = "0" (or the environment variable DIT_UPDATE_CHECK=0) and nothing is sent at all;
  * the request carries a FIXED generic User-Agent (GitHub requires one): no version, no machine id, no user name, no e-mail, no token.
    GitHub necessarily sees the IP address of any web request; nothing else about the user or the Mac is sent;
  * it only REPORTS (tag + release page URL). It never downloads or installs anything, so there is no update mechanism to attack;
  * the previous ETag is sent in If-None-Match, so an unchanged release costs a 304.

Persistence is a tiny `store` with get(key, default) / set(key, value): the server's settings table fits it, a dict wrapper fits tests.
Keys: update_check, update_last_check, update_etag, update_seen_tag, update_latest_tag, update_latest_url.
"""
from __future__ import annotations
import json, os, re, threading, time, urllib.error, urllib.request

REPO = "tunahanemre/2t5-dit-plus"                 # the ONE constant to change when the repository is created or renamed
API = "https://api.github.com/repos/%s/releases/latest"
USER_AGENT = "2T5-DIT-Plus"                         # fixed; never carries a version, a name or an address
TIMEOUT = 3.0
EVERY = 24 * 3600


def parse_version(tag):
    """'v1.2.3' / '1.2.3-rc1' -> (1, 2, 3). Only the numeric parts count; a pre-release suffix sorts below the plain release."""
    m = re.match(r"^[vV]?(\d+(?:\.\d+)*)(.*)$", (tag or "").strip())
    if not m:
        return None
    nums = tuple(int(x) for x in m.group(1).split("."))
    return nums + (0,) * (3 - len(nums)) if len(nums) < 3 else nums


def is_newer(latest_tag, current_version):
    a, b = parse_version(latest_tag), parse_version(current_version)
    if not a or not b:
        return False
    if a != b:
        return a > b
    # same numbers: the plain release beats a pre-release of it
    pre = lambda t: bool(re.search(r"-(?:rc|alpha|beta|pre)", t or "", re.I))
    return pre(current_version) and not pre(latest_tag)


def enabled(store):
    if os.environ.get("DIT_UPDATE_CHECK") == "0":
        return False
    return str(store.get("update_check", "1")) != "0"


def _fetch(url, etag):
    """-> (status, etag, body_dict|None). Raises on network errors; check() swallows them."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json", **({"If-None-Match": etag} if etag else {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.headers.get("ETag"), json.loads(r.read(200_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, etag, None
        raise


def check(store, current_version, *, busy=lambda: False, fetch=_fetch, now=time.time, repo=REPO, force=False):
    """Run one check if due. Returns {'checked': bool, 'available': bool, 'tag', 'url'} and NEVER raises."""
    out = {"checked": False, "available": False, "tag": store.get("update_latest_tag"), "url": store.get("update_latest_url")}
    try:
        if not enabled(store) or busy():
            return out
        last = float(store.get("update_last_check", 0) or 0)
        if not force and now() - last < EVERY:
            out["available"] = bool(out["tag"]) and is_newer(out["tag"], current_version)
            return out
        store.set("update_last_check", str(now()))                       # a failed try also waits a day: no retry storms
        out["checked"] = True
        status, etag, body = fetch(API % repo, store.get("update_etag"))
        if status == 200 and isinstance(body, dict) and body.get("tag_name") and not body.get("draft") and not body.get("prerelease"):
            store.set("update_etag", etag or "")
            store.set("update_latest_tag", str(body["tag_name"])[:40])
            u = str(body.get("html_url") or "")
            store.set("update_latest_url", u if u.startswith("https://github.com/") else "")
        out["tag"], out["url"] = store.get("update_latest_tag"), store.get("update_latest_url")
        out["available"] = bool(out["tag"]) and is_newer(out["tag"], current_version) and out["tag"] != store.get("update_seen_tag")
    except Exception:
        pass                                                              # offline, rate limit, bad JSON: silence
    return out


def dismiss(store):
    """The user closed the banner for this version."""
    if store.get("update_latest_tag"):
        store.set("update_seen_tag", store.get("update_latest_tag"))


def start_background(store, current_version, *, busy=lambda: False, on_result=None, delay=30.0):
    """One daemon thread: wait `delay` seconds after start, check if due, then re-check every 24 h. Returns the thread (Event .stop attribute)."""
    stop = threading.Event()

    def run():
        if stop.wait(delay):
            return
        while not stop.is_set():
            r = check(store, current_version, busy=busy)
            if on_result:
                try:
                    on_result(r)
                except Exception:
                    pass
            if stop.wait(EVERY):
                return
    t = threading.Thread(target=run, daemon=True, name="dit-update-check")
    t.stop = stop.set
    t.start()
    return t
