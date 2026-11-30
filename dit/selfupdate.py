"""Click-only self update.  The ONLY place that downloads an installer, and only `apply_update` / `start_updater` reach it: dit/updates.py (the daily check) never imports this module.

What one update does, in order (each step can stop it; nothing is installed unless every check before it passed):
  1. refuse while an offload runs, refuse on a source install (no <support>/install.json: updates are for the app download only);
  2. download ONLY the two files named exactly `2T5-DIT-plus-<version>-macos-arm64.dmg` and `SHA256SUMS.txt` of the update_asset_url / update_sums_url the daily check stored, over HTTPS,
     from exactly https://github.com/<this repository>/releases/download/<the offered tag>/<that name> (no user, port, query, fragment, '..' or escape), following at most two redirects and
     only to objects.githubusercontent.com or release-assets.githubusercontent.com; size caps; a fixed generic User-Agent;
  3. SHA-256 of the dmg must equal its line in SHA256SUMS.txt, a checksum published with the SAME release (bad hash = nothing installed). This proves the download is the file the release
     lists and that it arrived whole. It does NOT prove who published the release: a checksum served from the same place can be changed together with the file. Update only from this project's own releases;
  4. mount the dmg headless (`hdiutil attach -nobrowse -readonly`, never opens a window), copy the .app out, detach;
  5. `codesign --verify --deep --strict` on the copy: the app bundle is intact (nothing in it was changed after it was signed). When the installed app carries a real developer identity, the new
     one must carry the SAME team; an ad hoc or self-signed app has no team, so that comparison does not run for it and the signature says nothing about who made the app;
  6. the new runtime's MANIFEST version must be the version being installed;
  7. move the old app aside (never deleted) to <support>/removed/app-<old>-<stamp>/, put the new app, `installer.install` (old runtime renamed aside, plist rewritten with every DIT_* key of the old one kept, reloaded by its own label);
  8. health check for 30 s: ok, version equal, a database schema version (the service migrated its database on start);
  9. any failure after step 7: rollback (old app, old runtime and old plist back, reloaded, health checked again) and `rollback: true` in the audit line;
  10. ONE chained audit line for the whole attempt.
Never touches the maintainer's config, the data folder, the secrets folder or any drive. The service replaces itself, so the click route starts this as a separate one-shot launchd job (`start_updater`),
which outlives the `bootout` of the service.

Every outside effect is a parameter (runner, fetch_file, mount, copy_app, install, health, sleep), so tests run on a fake local feed and a fake dmg and never reach the network or launchd.
"""
from __future__ import annotations
import hashlib, json, os, plistlib, re, shutil, subprocess, sys, time, urllib.parse, urllib.request
from . import installer, updates

USER_AGENT = updates.USER_AGENT
MAX_DMG = 800 * 1024 * 1024
MAX_SUMS = 1024 * 1024
HEALTH_WAIT = 30.0
UPDATER_SUFFIX = ".updater"


class UpdateError(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code, self.text = code, text


def host_ok(url):
    """https only, and only GitHub's own hosts (github.com and *.githubusercontent.com, where release files are served)."""
    u = urllib.parse.urlparse(url or "")
    h = (u.hostname or "").lower()
    return u.scheme == "https" and (h == "github.com" or h.endswith(".githubusercontent.com"))


REDIRECT_HOSTS = ("objects.githubusercontent.com", "release-assets.githubusercontent.com")      # where GitHub serves the files of a release after github.com's own redirect
MAX_REDIRECTS = 2


def redirect_ok(url):
    """A redirect target: https, one of the two exact release file hosts, no user, password or port."""
    try:
        u = urllib.parse.urlparse(url or "")
        return u.scheme == "https" and (u.hostname or "").lower() in REDIRECT_HOSTS and u.netloc.lower() == (u.hostname or "").lower() and not u.username and not u.password
    except ValueError:
        return False


class _GithubOnly(urllib.request.HTTPRedirectHandler):
    """Follows at most MAX_REDIRECTS redirects, and only to REDIRECT_HOSTS (the first request goes to github.com itself)."""
    def __init__(self):
        super().__init__()
        self.hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.hops += 1
        if self.hops > MAX_REDIRECTS or not redirect_ok(newurl):
            raise UpdateError("redirect_refused", "the download was redirected away from GitHub's release files: refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url, dest, cap):
    """Stream `url` to `dest` (via dest.part), at most `cap` bytes. Private to this module: the click route is the only way here."""
    if not updates._github_path(url, r"/[^/]+/[^/]+/releases/download/[^/]+/[^/]+"):
        raise UpdateError("bad_url", "the update address is not a GitHub download address")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    n = 0
    part = dest + ".part"
    with urllib.request.build_opener(_GithubOnly).open(req, timeout=30) as r, open(part, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            n += len(b)
            if n > cap:
                raise UpdateError("too_big", "the download is larger than expected: stopped")
            f.write(b)
    os.rename(part, dest)


def _run(args):
    r = subprocess.run(list(args), capture_output=True, text=True, timeout=600)
    return r.returncode, r.stdout, r.stderr


def _mount(dmg, run):
    rc, out, err = run(["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-noverify", "-noautoopen", "-plist", dmg])
    if rc != 0:
        raise UpdateError("mount_failed", "the disk image could not be opened: %s" % (err or out)[:200])
    try:
        for e in plistlib.loads(out.encode("utf-8", "replace")).get("system-entities", []):
            if e.get("mount-point"):
                return e["mount-point"]
    except Exception:
        pass
    raise UpdateError("mount_failed", "the disk image has no volume")


def _detach(mp, run):
    run(["/usr/bin/hdiutil", "detach", mp])


def _copy_app(src, dst):
    rc, out, err = _run(["/usr/bin/ditto", src, dst])
    if rc != 0:
        raise UpdateError("copy_failed", "the app could not be copied out of the disk image: %s" % err[:200])


def parse_sums(text):
    return {m.group(2).strip(): m.group(1).lower() for m in (re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", l) for l in text.splitlines()) if m}


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _team(app, run):
    """The developer team of a signed app, None for an ad hoc signature (no identity)."""
    rc, out, err = run(["/usr/bin/codesign", "-dv", "--verbose=2", app])
    m = re.search(r"TeamIdentifier=(\S+)", out + err)
    return None if (not m or m.group(1) == "not") else m.group(1)


def _health(port):
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/health" % int(port), timeout=3) as r:
            return json.loads(r.read(100000).decode("utf-8", "replace"))
    except Exception:
        return None


def _wait_healthy(port, version, health, sleep, wait=HEALTH_WAIT):
    end, t = wait, 0.0
    while True:
        h = health(port)
        if isinstance(h, dict) and h.get("ok") is True and (version is None or h.get("version") == version) and isinstance(h.get("schema"), int) and h["schema"] >= 1:
            return h
        if t >= end:
            return None
        sleep(1.0)
        t += 1.0


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def preflight(store, current_version, *, busy=lambda: False, home=None, label=installer.DEFAULT_LABEL):
    """The refusals that need no download. Raises UpdateError; returns (paths, app_path, port, version, dmg name, dmg url, sums url). Nothing is changed."""
    tag = str(store.get("update_latest_tag") or "")
    ver = tag.lstrip("vV")
    dmg_url, sums_url = str(store.get("update_asset_url") or ""), str(store.get("update_sums_url") or "")
    if busy():
        raise UpdateError("busy", "an offload is running: the update waits until it is finished")
    if not updates.is_newer(tag, current_version):
        raise UpdateError("not_newer", "there is no newer version to install")
    p = installer.paths(home, label)
    try:
        with open(p["state"]) as f:
            state = json.load(f)
    except (OSError, ValueError):
        raise UpdateError("not_an_app_install", "this copy was not installed from the app download, so it cannot update itself")
    app_path, port = state.get("app_path"), int(state.get("port") or installer.DEFAULT_PORT)
    if not app_path or not os.path.isdir(app_path):
        raise UpdateError("app_missing", "the installed app was not found at %s" % app_path)
    name = updates.DMG % ver
    # the install step itself accepts only this repository's own release downloads of the offered tag: the exact shape https://github.com/<repo>/releases/download/<tag>/<asset name>
    if not (updates.asset_url_ok(dmg_url, tag, name) and updates.asset_url_ok(sums_url, tag, updates.SUMS)):
        raise UpdateError("no_asset", "this release has no installer for this Mac (expected %s and %s)" % (name, updates.SUMS))
    return p, app_path, port, ver, name, dmg_url, sums_url


def apply_update(store, current_version, *, busy=lambda: False, home=None, label=installer.DEFAULT_LABEL, runner=_run, fetch_file=_download, mount=None, detach=None,
                 copy_app=_copy_app, install=installer.install, launchctl=None, health=_health, sleep=time.sleep, audit=None, health_wait=HEALTH_WAIT):
    """Run one update from what the daily check stored. Returns {'ok', 'from', 'to', 'rollback', 'reason'}; writes one audit line; raises only for a refusal before anything changed (UpdateError)."""
    if audit is None:
        from . import audit as _a
        audit = _a.log
    mount = mount or (lambda dmg: _mount(dmg, runner))
    detach = detach or (lambda mp: _detach(mp, runner))
    launchctl = launchctl or installer._launchctl
    p, app_path, port, ver, name, dmg_url, sums_url = preflight(store, current_version, busy=busy, home=home, label=label)
    old_version = installer.runtime_version(p["runtime"]) or current_version
    work = os.path.join(p["support"], "updates", "%s-%s" % (ver, _stamp()))
    os.makedirs(work, exist_ok=True)
    res = {"ok": False, "from": old_version, "to": ver, "rollback": False, "reason": None, "sha256": None, "old_app": None}
    old_plist = None
    old_runtime_aside = None
    new_app_installed = False
    moved_old = None
    try:
        # ---- download + verify
        sums_p, dmg_p = os.path.join(work, updates.SUMS), os.path.join(work, name)
        fetch_file(sums_url, sums_p, MAX_SUMS)
        want = parse_sums(open(sums_p, encoding="utf-8", errors="replace").read()).get(name)
        if not want:
            raise UpdateError("no_hash", "SHA256SUMS.txt has no line for %s" % name)
        fetch_file(dmg_url, dmg_p, MAX_DMG)
        res["sha256"] = sha256_of(dmg_p)
        if res["sha256"] != want:
            raise UpdateError("bad_hash", "the downloaded installer does not match its published checksum: nothing was installed")
        # ---- open, copy out, check
        mp = mount(dmg_p)
        try:
            src = os.path.join(mp, os.path.basename(app_path))
            if not os.path.isdir(src):
                cands = [d for d in os.listdir(mp) if d.endswith(".app")]
                if not cands:
                    raise UpdateError("no_app", "the disk image holds no app")
                src = os.path.join(mp, cands[0])
            new_copy = os.path.join(work, "new", os.path.basename(app_path))
            os.makedirs(os.path.dirname(new_copy), exist_ok=True)
            copy_app(src, new_copy)
        finally:
            detach(mp)
        rc, out, err = runner(["/usr/bin/codesign", "--verify", "--deep", "--strict", new_copy])
        if rc != 0:
            raise UpdateError("bad_signature", "the new app's signature does not verify: nothing was installed")
        old_team = _team(app_path, runner)
        if old_team and _team(new_copy, runner) != old_team:
            raise UpdateError("other_signer", "the new app is signed by a different developer than the installed one: refused")
        rt = installer.bundle_runtime_dir(new_copy)
        if installer.runtime_version(rt) != ver:
            raise UpdateError("version_mismatch", "the installer says version %s but the release is %s" % (installer.runtime_version(rt), ver))
        # ---- swap (from here on a failure rolls back)
        try:
            old_plist = plistlib.load(open(p["plist"], "rb"))
        except (OSError, ValueError):
            old_plist = None
        extra = {k: v for k, v in ((old_plist or {}).get("EnvironmentVariables") or {}).items() if k.startswith("DIT_") and k != "DIT_PORT"}
        moved_old = os.path.join(p["removed"], "app-%s-%s" % (old_version, _stamp()))
        os.makedirs(moved_old, exist_ok=True)
        res["old_app"] = os.path.join(moved_old, os.path.basename(app_path))
        shutil.move(app_path, res["old_app"])
        shutil.move(new_copy, app_path)
        new_app_installed = True
        r = install(app_path, consent=True, home=home, label=label, port=port, load=True, runner=launchctl, extra_env=extra)
        old_runtime_aside = (r or {}).get("old_runtime")
        if _wait_healthy(port, ver, health, sleep, health_wait) is None:
            raise UpdateError("health_failed", "the new version did not come up healthy within %d seconds" % int(health_wait))
        res["ok"] = True
    except UpdateError as e:
        res["reason"] = e.code
    except Exception as e:                                   # any other failure after the swap is handled the same way
        res["reason"] = "error: %s" % str(e)[:200]
    if not res["ok"] and new_app_installed:
        res["rollback"] = True
        try:
            _rollback(p, label, port, app_path, res["old_app"], old_runtime_aside, old_plist, launchctl, old_version, health, sleep, health_wait)
        except Exception as e:
            res["reason"] = "%s; rollback problem: %s" % (res["reason"], str(e)[:160])
    try:
        audit("update_install", **{k: res[k] for k in ("from", "to", "ok", "rollback", "reason", "sha256", "old_app")})
    except Exception:
        pass
    if res["reason"] and not new_app_installed and not res["ok"]:
        raise _Refused(res)
    return res


class _Refused(UpdateError):
    """A failure before anything was swapped: carries the result dict so the caller can show the reason."""
    def __init__(self, res):
        super().__init__(res["reason"], res["reason"])
        self.result = res


def _rollback(p, label, port, app_path, old_app, runtime_aside, old_plist, launchctl, old_version, health, sleep, health_wait):
    """Put the previous app, runtime and plist back, reload, check health. Nothing is deleted: the failed new files are renamed aside."""
    st = _stamp()
    dom = "gui/%d" % os.getuid()
    launchctl(["bootout", "%s/%s" % (dom, label)])
    if os.path.isdir(app_path) and old_app and os.path.isdir(old_app):
        shutil.move(app_path, os.path.join(os.path.dirname(old_app), "failed-new-" + os.path.basename(app_path) + "-" + st))
        shutil.move(old_app, app_path)
    if runtime_aside and os.path.isdir(runtime_aside):
        if os.path.isdir(p["runtime"]):
            os.rename(p["runtime"], p["runtime"] + ".failed-" + st)
        os.rename(runtime_aside, p["runtime"])
    if old_plist is not None:
        installer._write_plist_atomic(p["plist"], old_plist)
    launchctl(["bootstrap", dom, p["plist"]])
    if _wait_healthy(port, old_version, health, sleep, health_wait) is None:
        raise UpdateError("rollback_unhealthy", "the previous version did not answer after the rollback")


_REASONS = {"busy": "An offload was running, so nothing was installed.", "bad_hash": "The download did not match its checksum. Nothing was installed.",
            "bad_signature": "The new app's signature did not verify. Nothing was installed.", "other_signer": "The new app is signed by someone else. Nothing was installed.",
            "health_failed": "The new version did not start properly, so the old version was put back.", "no_asset": "This release has no installer for this Mac.",
            "version_mismatch": "The installer does not match the release. Nothing was installed.", "not_an_app_install": "This copy cannot update itself."}


def last_result(home=None, label=installer.DEFAULT_LABEL):
    """The outcome of the last update attempt in plain words, for the page: {'ok', 'text', 'at', 'from', 'to'} or None."""
    p = installer.paths(home, label)
    try:
        with open(os.path.join(p["support"], "updates", "last-result.json")) as f:
            r = json.load(f)
    except (OSError, ValueError):
        return None
    if r.get("ok"):
        text = "Updated from %s to %s." % (r.get("from"), r.get("to"))
    else:
        code = str(r.get("reason") or "").split(":")[0]
        text = _REASONS.get(code) or r.get("text") or "The update did not finish."
        if r.get("rollback"):
            text += " The previous version is running again."
    return {"ok": bool(r.get("ok")), "text": text, "at": r.get("at"), "from": r.get("from"), "to": r.get("to")}


def start_updater(store, current_version, *, home=None, label=installer.DEFAULT_LABEL, launchctl=None):
    """Called by the click route. The service is about to replace itself, so the work runs in a separate one-shot launchd job (`<label>.updater`) that survives the service's bootout.
    The job runs this module with the service's own python and environment, and writes <support>/updates/last-result.json."""
    launchctl = launchctl or installer._launchctl
    p = installer.paths(home, label)
    try:
        pl = plistlib.load(open(p["plist"], "rb"))
    except (OSError, ValueError):
        raise UpdateError("no_plist", "the service's launch file was not found")
    keys = ("update_latest_tag", "update_asset_url", "update_sums_url")
    job = {"Label": label + UPDATER_SUFFIX, "ProgramArguments": [pl["ProgramArguments"][0], "-m", "dit.selfupdate", "apply", "--current", current_version, "--home", installer._home(home), "--label", label,
                                                                  ] + sum([["--" + k.replace("_", "-"), str(store.get(k) or "")] for k in keys], []),
           "EnvironmentVariables": pl.get("EnvironmentVariables", {}), "WorkingDirectory": pl.get("WorkingDirectory", p["support"]), "RunAtLoad": True, "KeepAlive": False,
           "StandardOutPath": os.path.join(p["logs"], "updater.out.log"), "StandardErrorPath": os.path.join(p["logs"], "updater.err.log")}
    path = os.path.join(p["support"], "updates", label + UPDATER_SUFFIX + ".plist")
    installer._write_plist_atomic(path, job)
    dom = "gui/%d" % os.getuid()
    launchctl(["bootout", "%s/%s" % (dom, label + UPDATER_SUFFIX)])
    rc, txt = launchctl(["bootstrap", dom, path])
    if rc != 0:
        raise UpdateError("updater_not_started", "the update could not be started: %s" % txt[:160])
    return {"started": True, "job": label + UPDATER_SUFFIX}


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="python -m dit.selfupdate")
    ap.add_argument("cmd", choices=["apply"])
    ap.add_argument("--current", required=True)
    ap.add_argument("--home")
    ap.add_argument("--label", default=installer.DEFAULT_LABEL)
    ap.add_argument("--update-latest-tag", default="")
    ap.add_argument("--update-asset-url", default="")
    ap.add_argument("--update-sums-url", default="")
    a = ap.parse_args(argv)
    store = {"update_latest_tag": a.update_latest_tag, "update_asset_url": a.update_asset_url, "update_sums_url": a.update_sums_url}

    class S(dict):
        def set(self, k, v): self[k] = v
    s = S(store)
    p = installer.paths(a.home, a.label)
    try:
        res = apply_update(s, a.current, home=a.home, label=a.label)
    except _Refused as e:
        res = e.result
    except UpdateError as e:
        res = {"ok": False, "reason": e.code, "text": e.text}
    os.makedirs(os.path.join(p["support"], "updates"), exist_ok=True)
    with open(os.path.join(p["support"], "updates", "last-result.json"), "w") as f:
        json.dump({**res, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}, f, indent=1)
    installer._launchctl(["bootout", "gui/%d/%s" % (os.getuid(), a.label + UPDATER_SUFFIX)])
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
