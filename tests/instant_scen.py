"""The click -> paint scenarios of the INSTANT checks (see instant_lib.py). run_all(env, groups) returns {name: {"ms": first paint, "ms2": page whole (tabs), "ok": bool, "all": [samples]}}.
Every scenario is one user action; the quick, repeatable ones are run 3 times and the middle value is kept (this Mac is busy: one sample is noise)."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from instant_lib import Env, Fake, drive_card, waiting_card, running_card, mock_library

TABS = ["library", "dailies", "sync", "drives", "reports", "calc", "settings", "offload"]
FIRST = "!!window.__w && window.__w.v === document.body.dataset.view && !document.querySelector('#main .skel')"
WHOLE = "!!window.__done && window.__done.v === document.body.dataset.view && !document.querySelector('#main .skel')"


def tab_once(env, v):
    first = WHOLE if v == "sync" else FIRST          # the Sync page draws into its own host, not #main.innerHTML: its first paint is when its view function is done
    return env.measure("window.__w = null; window.__done = null; document.querySelector('.tab[data-v=\"%s\"]').click();" % v,
                       "document.body.dataset.tab === '%s' && %s" % (v, first), 25000, "document.body.dataset.tab === '%s' && %s" % (v, WHOLE))


def wait_for_js(env, js, ms=40000):
    waited = 0
    while waited < ms:
        if env.pg.evaluate(js):
            return True
        env.pg.wait_for_timeout(150); waited += 150
    return False


def run_all(env, groups):
    res = {}
    pg = env.pg
    g = lambda n: n in groups

    if g("tab"):
        env.go("offload")
        env.settle(2500)
        for v in TABS:                                   # first visit of each page since the page was loaded
            res["tab %s (first visit)" % v] = tab_once(env, v); env.settle(1500)
        for v in TABS:                                   # coming back to it
            res["tab %s (again)" % v] = env.median(3, lambda: (env.go("offload"), tab_once(env, v), env.settle(900))[1])

    if g("project"):
        env.go("setup")
        wait_for_js(env, "document.querySelectorAll('[data-a=activate]').length > 1")
        names = pg.evaluate("[...document.querySelectorAll('[data-a=activate]')].map(b => [b.dataset.id, b.textContent, b.classList.contains('pri')])")
        tgt = [n for n in names if not n[2]]
        if tgt:
            res["project switch (header)"] = env.measure("document.querySelector('[data-a=activate][data-id=\"%s\"]').click();" % tgt[0][0],
                                                         "document.getElementById('proj').textContent.indexOf(%s) >= 0" % json.dumps(tgt[0][1][8:]))
            env.settle(2500)
            wait_for_js(env, "document.querySelectorAll('[data-a=activate]').length > 1")
            names = pg.evaluate("[...document.querySelectorAll('[data-a=activate]')].map(b => [b.dataset.id, b.textContent, b.classList.contains('pri')])")
            tgt = [n for n in names if not n[2]]
            if not tgt: raise RuntimeError("Setup did not list a second project in time")
            res["project switch (Setup highlight)"] = env.measure("document.querySelector('[data-a=activate][data-id=\"%s\"]').click();" % tgt[0][0],
                                                                  "document.querySelector('[data-a=activate][data-id=\"%s\"]').classList.contains('pri')" % tgt[0][0])
            env.settle(2500)

    if g("settings"):
        env.go("system")
        wait_for_js(env, "!!document.querySelector('[data-set=\"source_verify\"]')", 60000)
        res["settings save (toast)"] = env.median(3, lambda: (env.measure("document.querySelector('[data-set=\"source_verify\"]').click();",
                                                                           "document.getElementById('toast').classList.contains('on') && /Saved/.test(document.getElementById('toast').textContent)"), env.settle(1500))[0])
        env.settle(800)

    if g("fake"):
        fk = Fake(pg)
        fk.cards = [drive_card(1), drive_card(2), waiting_card(1), running_card(1)]
        env.go("offload")
        wait_for_js(env, "!!document.querySelector('.dc[data-key=\"drv2\"]') && !!document.querySelector('[data-nc-key]')")
        env.settle(1500)
        res["role button: Use as Copy A"] = env.measure(
            "document.querySelector('.dc[data-key=\"drv2\"] [data-a=assigntile][data-role=A]').click();",
            "!!(document.querySelector('.dc[data-key=\"drv2\"] .dr-chips .chip.ok') && /Copy A/.test(document.querySelector('.dc[data-key=\"drv2\"] .dr-chips .chip.ok').textContent))")
        env.settle(1800)
        res["Copy A/B choose (chooser)"] = env.measure(
            "(() => { const s = document.querySelector('[data-nc-key] [data-ch-select=\"B\"]'); s.value = 'id:101'; s.dispatchEvent(new Event('change', {bubbles: true})); })();",
            "!!(document.querySelector('[data-nc-key] [data-ch-select=\"B\"]') && /BACKUP-1/.test(document.querySelector('[data-nc-key] [data-ch-select=\"B\"]').selectedOptions[0].textContent) && /Copy B/.test(document.querySelector('[data-nc-key] [data-ch-role=\"B\"] .ch-st').textContent + ' Copy B'))")
        env.settle(1800)
        res["pause a copy"] = env.measure("document.querySelector('.dc[data-key=\"rc1\"] [data-a=pause]').click();",
                                          "!!document.querySelector('.dc[data-key=\"rc1\"] [data-a=retry]') || /Pausing|Paused/.test(document.querySelector('.dc[data-key=\"rc1\"] .state').textContent)")
        env.settle(1800)
        res["retry a copy"] = env.measure("document.querySelector('.dc[data-key=\"rc1\"] [data-a=retry]').click();",
                                          "!!document.querySelector('.dc[data-key=\"rc1\"] [data-a=pause]') || /Retrying|Copying/.test(document.querySelector('.dc[data-key=\"rc1\"] .state').textContent)")
        env.settle(1800)
        res["card Details open"] = env.median(3, lambda: (env.measure("window.__was = document.querySelector('.dc[data-key=\"rc1\"] details').open; document.querySelector('.dc[data-key=\"rc1\"] details summary').click();",
                                                                     "document.querySelector('.dc[data-key=\"rc1\"] details').open !== window.__was"), env.settle(500))[0])
        res["Start copying"] = env.measure("document.querySelector('[data-nc-start]').click();",
                                           "!!document.querySelector('.dc[data-key=\"wc1\"] [data-prog]') || !!document.querySelector('.dc[data-key=\"wc1\"] .state') && /Start|Copying/.test(document.querySelector('.dc[data-key=\"wc1\"] .state').textContent)")
        env.settle(1800)
        pg.unroute_all(behavior="ignoreErrors")
        pg.route("**/api/node/macs", lambda r: r.fulfill(status=200, content_type="application/json", body='{"macs": []}'))
        env.clips = mock_library(pg, 200)

    if g("clips"):
        env.go("library")
        wait_for_js(env, "document.querySelectorAll('#lib .clr').length > 0")
        env.settle(1500)
        def kind_sound():
            r = env.measure("document.querySelector('#lkind [data-kind=\"sound\"]').click();", "document.querySelector('#lkind [data-kind=\"sound\"]').getAttribute('aria-pressed') === 'true' && !!document.querySelector('#lib .list-empty, #lib .clr')")
            env.settle(500); return r
        def kind_all():
            r = env.measure("document.querySelector('#lkind [data-kind=\"all\"]').click();", "document.querySelector('#lkind [data-kind=\"all\"]').getAttribute('aria-pressed') === 'true' && document.querySelectorAll('#lib .clr').length > 0")
            env.settle(900); return r
        r_s, r_a = [], []
        for _ in range(3):
            r_s.append(kind_sound()); r_a.append(kind_all())
        res["clips filter: Sound"] = sorted(r_s, key=lambda r: r["ms"])[1]
        res["clips filter: All (back to the full list)"] = sorted(r_a, key=lambda r: r["ms"])[1]
        gr = []
        for _ in range(3):
            gr.append(env.measure("document.getElementById('lgrid').click();", "document.getElementById('lgrid').textContent === 'List' && document.querySelectorAll('#lib .clr').length > 0"))
            env.settle(900)
            pg.evaluate("(() => { const e = document.getElementById('lgrid'); if (e && e.textContent === 'List') e.click(); })()")
            env.settle(900)
        res["clips: Grid view"] = sorted(gr, key=lambda r: r["ms"])[1]
        res["clip drawer open"] = env.measure("document.querySelector('#lib .clr [data-drawer]').click();", "!!document.querySelector('.drw, .dwr.on')")
        env.settle(900); pg.keyboard.press("Escape"); env.settle(700)
        res["alerts drawer open"] = env.measure("document.getElementById('alerts-btn').click();", "!!document.querySelector('.al-panel')")
        env.settle(900); pg.keyboard.press("Escape"); env.settle(700)
        res["player open"] = env.measure("DITPlayer.open(%s);" % json.dumps(env.clips[0]), "!!document.querySelector('.plyr.on')")
        env.settle(900)
        pg.evaluate("(() => { try { DITPlayer.close(); } catch (e) {} })()")
        env.settle(600)
    return res


def table(rows):
    lines = ["%-46s %8s %8s  %s" % ("action", "paint ms", "whole ms", "samples")]
    for k, v in rows.items():
        lines.append("%-46s %8.0f %8s  %s%s" % (k, v.get("ms", -1), ("%.0f" % v["ms2"]) if v.get("ms2") is not None else "", v.get("all", ""), "" if v.get("ok") else "  NOT PAINTED within the timeout %s" % (v.get("err") or "")))
    return "\n".join(lines)
