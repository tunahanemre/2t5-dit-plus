"""Daily "is there a newer version" check against the GitHub Releases API.  It only REPORTS; installing is dit/selfupdate.py and only on a click.

Properties, all tested in tests/test_installer_modules.py and tests/test_selfupdate.py (a fake local feed, never the real GitHub):
  * ONE GET of  https://api.github.com/repos/<owner>/<repo>/releases?per_page=5  at most once per 24 hours, with a 3 second timeout. The list endpoint, not /releases/latest:
    "latest" never returns a pre-release, and every 0.x release is one;
  * drafts are ignored; the highest SemVer wins; a pre-release is offered only to someone who already runs a pre-release (a 0.x version or one with a -suffix);
  * every error (offline, DNS, rate limit, bad JSON, no release yet) is swallowed: it can never delay a card, block the page or raise an alert;
  * opt-out: setting `update_check` = "0" (or the environment variable DIT_UPDATE_CHECK=0) and nothing is sent at all;
  * the request carries a FIXED generic User-Agent (GitHub requires one): no version, no machine id, no user name, no e-mail, no token.
    GitHub necessarily sees the IP address of any web request; nothing else about the user or the Mac is sent;
  * the previous ETag is sent in If-None-Match, so an unchanged feed costs a 304 (which also keeps the rate limit free).

Persistence is a tiny `store` with get(key, default) / set(key, value): the server's settings table fits it, a dict wrapper fits tests.
Keys: update_check, update_last_check, update_etag, update_seen_tag, update_latest_tag, update_latest_url, update_asset_url, update_sums_url.
This module never downloads an installer and never imports dit.selfupdate: the download exists only behind the click route.
"""
from __future__ import annotations
import json, os, re, threading, time, urllib.error, urllib.parse, urllib.request

REPO = "tunahanemre/2t5-dit-plus"                 # the ONE constant to change when the repository is created or renamed
API = "https://api.github.com/repos/%s/releases?per_page=5"
USER_AGENT = "2T5-DIT-Plus"                         # fixed; never carries a version, a name or an address
TIMEOUT = 3.0
EVERY = 24 * 3600
DMG = "2T5-DIT-plus-%s-macos-arm64.dmg"
SUMS = "SHA256SUMS.txt"

_SEMVER = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


def parse_semver(tag):
    """'v1.2.3-rc.1' -> ((1, 2, 3), 'rc.1'); None when it is not a version. 'v2' is 2.0.0."""
    m = _SEMVER.match((tag or "").strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)), m.group(4)


def _pre_key(pre):
    """SemVer precedence of the pre-release part: none beats any; numeric parts compare as numbers and sort below words."""
    if pre is None:
        return (1,)
    return (0,) + tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))


def sort_key(tag):
    p = parse_semver(tag)
    return None if p is None else (p[0], _pre_key(p[1]))


def is_newer(latest_tag, current_version):
    a, b = sort_key(latest_tag), sort_key(current_version)
    return bool(a and b and a > b)


def on_prerelease(current_version):
    """Every 0.x version counts as a pre-release; so does any version with a -suffix."""
    p = parse_semver(current_version)
    return bool(p and (p[1] is not None or p[0][0] == 0))


def pick(releases, current_version):
    """From one page of releases: the highest-SemVer non-draft one this user may be offered, or None."""
    allow_pre = on_prerelease(current_version)
    best = None
    for r in releases if isinstance(releases, list) else []:
        if not isinstance(r, dict) or r.get("draft") or not r.get("tag_name"):
            continue
        p = parse_semver(str(r["tag_name"]))
        if p is None:
            continue
        if (r.get("prerelease") or p[1] is not None) and not allow_pre:
            continue
        k = sort_key(str(r["tag_name"]))
        if best is None or k > best[0]:
            best = (k, r)
    return best[1] if best else None


def _github_path(url, pattern):
    """The re.Match of `pattern` on the PATH of a plain github.com https address, else None: https, host exactly github.com, no user, password, port, query, fragment or parameters,
    no '..', '//' or percent-escape anywhere in the path."""
    try:
        if not isinstance(url, str) or not url or len(url) > 400 or any(c in url for c in " \t\r\n\\"):
            return None
        u = urllib.parse.urlparse(url)
        if u.scheme != "https" or u.netloc.lower() != "github.com" or u.username or u.password or u.port is not None or u.query or u.fragment or u.params:
            return None
    except ValueError:
        return None
    if "%" in u.path or "//" in u.path or ".." in u.path.split("/"):
        return None
    return re.fullmatch(pattern, u.path)


def asset_url_ok(url, tag, name, repo=REPO):
    """True only for https://github.com/<repo>/releases/download/<tag>/<name>: this repository, the offered tag and the exact asset name, nothing else."""
    m = _github_path(url, r"/%s/releases/download/([^/]+)/([^/]+)" % re.escape(repo))
    return bool(m) and m.group(1) == str(tag) and m.group(2) == name


def release_page_ok(url, tag, repo=REPO):
    """True only for https://github.com/<repo>/releases/tag/<tag>."""
    m = _github_path(url, r"/%s/releases/tag/([^/]+)" % re.escape(repo))
    return bool(m) and m.group(1) == str(tag)


def assets_of(release, repo=REPO):
    """-> (dmg_url, sums_url): the two files of the release named exactly like the version, served from this repository's own release downloads under the release's own tag; '' when missing."""
    tag = str(release.get("tag_name", ""))
    ver = tag.lstrip("vV")
    want = {DMG % ver: "", SUMS: ""}
    for a in release.get("assets") or []:
        n, u = (a or {}).get("name"), str((a or {}).get("browser_download_url") or "")
        if n in want and asset_url_ok(u, tag, n, repo):
            want[n] = u
    return want[DMG % ver], want[SUMS]


def asset_size(release):
    """Bytes of the dmg asset when the feed gives it, else 0."""
    ver = str(release.get("tag_name", "")).lstrip("vV")
    for a in release.get("assets") or []:
        if (a or {}).get("name") == DMG % ver:
            try:
                return max(0, int(a.get("size") or 0))
            except (TypeError, ValueError):
                return 0
    return 0


def enabled(store):
    if os.environ.get("DIT_UPDATE_CHECK") == "0":
        return False
    return str(store.get("update_check", "1")) != "0"


def _fetch(url, etag):
    """-> (status, etag, body|None). Raises on network errors; check() swallows them."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json", **({"If-None-Match": etag} if etag else {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.headers.get("ETag"), json.loads(r.read(1_000_000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, etag, None
        raise


def _result(store, current_version):
    tag = store.get("update_latest_tag")
    return {"tag": tag, "url": store.get("update_latest_url"), "asset": store.get("update_asset_url") or "", "sums": store.get("update_sums_url") or "", "size": int(store.get("update_asset_size") or 0),
            "available": bool(tag) and is_newer(tag, current_version) and tag != store.get("update_seen_tag")}


def check(store, current_version, *, busy=lambda: False, fetch=_fetch, now=time.time, repo=REPO, force=False):
    """Run one check if due. Returns {'checked', 'available', 'tag', 'url', 'asset', 'sums'} and NEVER raises."""
    out = {"checked": False, "available": False, "tag": store.get("update_latest_tag"), "url": store.get("update_latest_url"), "asset": "", "sums": ""}
    try:
        if not enabled(store) or busy():
            return out
        last = float(store.get("update_last_check", 0) or 0)
        if not force and now() - last < EVERY:
            return {**out, **_result(store, current_version)}
        store.set("update_last_check", str(now()))                       # a failed try also waits a day: no retry storms
        out["checked"] = True
        status, etag, body = fetch(API % repo, store.get("update_etag"))
        if status == 200:
            rel = pick(body, current_version)
            store.set("update_etag", etag or "")
            if rel:
                store.set("update_latest_tag", str(rel["tag_name"])[:40])
                u = str(rel.get("html_url") or "")
                store.set("update_latest_url", u if release_page_ok(u, str(rel["tag_name"]), repo) else "")
                dmg, sums = assets_of(rel, repo)
                store.set("update_asset_url", dmg)
                store.set("update_sums_url", sums)
                store.set("update_asset_size", asset_size(rel))
        out.update(_result(store, current_version))
        out["checked"] = True
    except Exception:
        pass                                                              # offline, rate limit, bad JSON: silence
    return out


def dismiss(store):
    """The user closed the banner for this version."""
    if store.get("update_latest_tag"):
        store.set("update_seen_tag", store.get("update_latest_tag"))


def start_background(store, current_version, *, busy=lambda: False, on_result=None, delay=30.0):
    """One daemon thread: wait `delay` seconds after start, check if due, then re-check every 24 h. Returns the thread (.stop() ends it)."""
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
