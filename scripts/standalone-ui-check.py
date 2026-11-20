#!/usr/bin/env python3
"""One headless browser check of a standalone app's window (2T5 Player+ or 2T5 Sync+).

    python3 scripts/standalone-ui-check.py <player|sync> "<path to the app's executable>" [<screenshot.png>]

The app is started with `--selftest-ui`: its own service, a demo loaded through the shell, and the shell's own handler (the one the window uses) served on a loopback port. This script loads that
address in ONE headless Playwright Chromium (temporary profile, closed at the end; the machine-wide browser slot applies), checks the page, and stops the app by closing its stdin.
Nothing opens on a screen. Run it with the Python that has Playwright (pyenv 3.10.12).
"""
import json, os, subprocess, sys, tempfile, time

which, exe = sys.argv[1], sys.argv[2]
shot = sys.argv[3] if len(sys.argv) > 3 else None
want = {"player": {"title": "2T5 Player+", "text": "demo.mp4"}, "sync": {"title": "2T5 Sync+", "text": "A001C001.mp4"}}[which]
home = tempfile.mkdtemp(prefix="sa-ui-home-")
env = {"HOME": home, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "TMPDIR": os.environ.get("TMPDIR", "/tmp"), "DIT_NO_GUI_OPEN": "1", "DIT_NO_MACOS_NOTIFY": "1"}
app = subprocess.Popen([exe, "--selftest-ui"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
res = {"app": which, "ok": False, "checks": []}


def check(name, ok, detail=""):
    res["checks"].append({"check": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("ok   " if ok else "FAIL ") + name + (" - " + str(detail)[:200] if detail else ""))
    return ok


url = None
t0 = time.time()
while time.time() - t0 < 150:
    line = app.stdout.readline()
    if not line:
        break
    if line.startswith("UI http"):
        url = line.split()[1]
        break
    if line.startswith("UI-ERROR"):
        check("app started its UI server", False, line.strip())
        break
try:
    if not check("app started its UI server (--selftest-ui)", bool(url), url or "no UI line"):
        raise SystemExit(1)
    from playwright.sync_api import sync_playwright
    errors, bad_requests, pageerrors = [], [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)             # ONE headless Chromium, closed in the finally below
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = ctx.new_page()
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: pageerrors.append(str(e)))
            page.on("response", lambda r: bad_requests.append("%d %s" % (r.status, r.url.replace(url, "/"))) if r.status >= 400 else None)
            r = page.goto(url, wait_until="load", timeout=60000)
            check("page answers 200", r and r.status == 200, r.status if r else "no response")
            check("title is branded", want["title"] in page.title(), page.title())
            ok = False
            try:
                page.wait_for_function("t => document.body.innerText.includes(t) || document.documentElement.innerHTML.includes(t)", arg=want["text"], timeout=30000)
                ok = True
            except Exception:
                pass
            check("the demo is shown in the window (%s)" % want["text"], ok)
            if which == "player":
                page.wait_for_timeout(3000)
                n = page.evaluate("() => ({video: document.querySelectorAll('video').length, canvas: document.querySelectorAll('canvas').length, ready: [...document.querySelectorAll('video')].map(v => v.readyState)})")
                check("the player has a picture element", n["video"] + n["canvas"] > 0, n)
            body = page.inner_text("body")
            check("no embedded DIT+ names on the page", "DIT+" not in body and "SYNC+" not in body, [w for w in ("DIT+", "SYNC+") if w in body])
            if shot:
                page.screenshot(path=shot)
            check("no uncaught page errors", not pageerrors, pageerrors)
        finally:
            browser.close()
    res["console_errors"], res["http_errors"], res["page_errors"] = errors, bad_requests, pageerrors
    print("console errors: %d  http >= 400: %d  %s" % (len(errors), len(bad_requests), bad_requests[:8]))
    res["ok"] = all(c["ok"] for c in res["checks"])
finally:
    try:
        app.stdin.close()                                       # the app stops its service and exits
        app.wait(timeout=30)
    except Exception:
        app.terminate()
    print(json.dumps({k: v for k, v in res.items() if k != "checks"} | {"failed": [c["check"] for c in res["checks"] if not c["ok"]]}))
sys.exit(0 if res["ok"] else 1)
