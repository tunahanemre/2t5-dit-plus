"""Clips round 2 against the REAL backend (feature/ui2-api merged): no mock at all. A private server (sandbox port 2710) holds a real synced take (camera clip + boom WAV) and a loose WAV
(tests/ui_avsync_seed.py). Checks the contract the page was built against: GET/POST /api/collections (smart filter keys, per-value, delete + restore, ?q= search), the card's edits through
/api/clip/fields and /api/clip/fields/bulk, the grid cards and sound cards (A and B) on real library rows, and GET /api/nle/icons with the real PNGs served by /api/nle/icons/<name>.png.
ONE headless Playwright Chromium, temp profile. usage: DIT_NO_GUI_OPEN=1 DIT_NO_MACOS_NOTIFY=1 PATH=/opt/homebrew/bin:$PATH ~/.pyenv/shims/python3 tests/ui_clips2_real.py [SHOT_DIR]"""
import json, os, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clips2_rig import Rig, PORT

SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
if SHOTS:
    os.makedirs(SHOTS, exist_ok=True)
R = {"pass": 0, "fail": []}


def opencol(pg):
    """The Collections DRAWER (2026-11-10): closed at first; the Collections button opens it."""
    if not pg.evaluate("!!document.querySelector('#dx-col.on')"):
        pg.click("#lcol"); pg.wait_for_selector("#dx-col.on"); pg.wait_for_timeout(350)


def closecol(pg):
    if pg.evaluate("!!document.querySelector('#dx-col.on')"):
        pg.click("#colp .dw-x"); pg.wait_for_timeout(450)


def colclick(pg, sel):
    opencol(pg); pg.click(sel)


def barclick(pg, sel):
    closecol(pg); pg.click(sel)


def ct(pg):
    opencol(pg); return pg.inner_text("#colp")


def ncol(pg):
    opencol(pg); return pg.locator("#colp .col-it").count()


def ck(name, cond, info=""):
    if cond:
        R["pass"] += 1
    else:
        R["fail"].append("%s %s" % (name, info)); print("FAIL", name, info)


def api(path, body=None):
    r = urllib.request.Request("http://127.0.0.1:%d/api%s" % (PORT, path), method="POST" if body is not None else "GET", data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=30).read().decode())


def settle(pg, ms=500):
    pg.wait_for_timeout(ms)


def main():
    r = Rig(real=True); out = {"ok": False, "browser_instances": 1}
    try:
        lib = api("/library")["clips"]; vids = [c for c in lib if c["kind"] == "video"]; snds = [c for c in lib if c["kind"] == "sound"]
        ck("the seeded library has a video and two sound files", len(vids) == 1 and len(snds) == 2, "%d %d" % (len(vids), len(snds)))
        v = vids[0]; vname = v["rel"].split("/")[-1]
        r.browser(); pg = r.page(1440, 900, "dark"); r.open_clips(pg); pg.wait_for_selector(".cc", timeout=10000); settle(pg, 700)
        ck("real rows: 3 cards (1 video + 2 sound) in option A", pg.locator(".cc").count() == 3, str(pg.locator(".cc").count()))
        st = pg.evaluate("() => Object.fromEntries([...document.querySelectorAll('.cc')].map(c => [c.dataset.k.split('|').pop().split('/').pop(), c.querySelector('.cc-stt').textContent]))")
        ck("real video card: status line says Synced · <sound> <confidence>%", st[vname].startswith("Synced · ") and "%" in st[vname], str(st))
        ck("real sound cards: the linked one names its video, the loose one says no video", any(s.startswith("Synced · ") for k, s in st.items() if k != vname) and any(s == "Not linked to a video" for s in st.values()), str(st))
        ck("real cards: video and unlinked sound cards the same height", len(pg.evaluate("[...new Set([...document.querySelectorAll('.cc:not(.cs)')].map(e => Math.round(e.getBoundingClientRect().height)))]")) == 1)
        # card edits through the real API
        pg.click(".cc.vid [data-rate='4']"); settle(pg, 600)
        lib = api("/library")["clips"]; v = [c for c in lib if c["kind"] == "video"][0]
        ck("star click saved through the real /api/clip/fields", (v["user"].get("rating") or {}).get("v") == 4, str(v["user"]))
        pg.click(".cc.vid >> text=Edit"); pg.wait_for_selector(".drw.on"); settle(pg, 500)
        pg.fill(".drw [data-f=scene]", "12A"); pg.press(".drw [data-f=scene]", "Tab"); settle(pg, 700)
        v = [c for c in api("/library")["clips"] if c["kind"] == "video"][0]; ck("an edit in the drawer saved the scene (real API)", (v["user"].get("scene") or {}).get("v") == "12A", str(v["user"])); pg.keyboard.press("Escape"); settle(pg, 400)
        # collections against the real API
        ck("collections panel is there (the real GET /api/collections answered)", pg.locator("#lcol:not([hidden])").count() == 1 and ct(pg) != "")
        ck("empty list says so", "no collections yet" in ct(pg).lower() or ncol(pg) >= 1)
        colclick(pg, "#colp [data-colnew]"); pg.wait_for_selector(".dlg"); pg.fill("[data-cf=scene]", "12A"); pg.select_option("[data-cf=rating]", "4"); pg.click(".dlg >> text=Make collection"); settle(pg, 1000)
        cols = api("/collections"); sm = [c for c in cols if c["kind"] == "smart"]
        ck("POST /api/collections accepted {scene, rating} (the keys the real backend knows)", len(sm) == 1 and sm[0]["source"]["filter"] == {"scene": "12A", "rating": 4} and sm[0]["count"] == 2, str(cols))   # the clip and the sound file linked to it (a take is its video plus its sound)
        ck("it opened by itself and shows its two members (the clip + its linked sound)", pg.locator(".cc").count() == 2 and "2 clips" in pg.inner_text("#colbar") and pg.locator("#colbar.on").count() == 1, "%d %s" % (pg.locator(".cc").count(), pg.inner_text("#colbar")))
        pg.fill("#lq", "zzz-nothing"); settle(pg, 900); ck("search inside a collection is the server's (?q=): no match = empty state", pg.locator(".cc").count() == 0 and "no clips match" in pg.inner_text("#lib").lower(), pg.inner_text("#lib")[:100]); pg.fill("#lq", ""); settle(pg, 800)
        ck("clearing the search brings the members back", pg.locator(".cc").count() == 2)
        barclick(pg, "#colbar >> text=Show all clips"); settle(pg, 800); ck("Show all clips: the whole library again", pg.locator(".cc").count() == 3)
        colclick(pg, "#colp [data-colper]"); pg.wait_for_selector(".dlg"); pg.click(".dlg >> text=Make them"); settle(pg, 1000)
        cols = api("/collections"); per = [c for c in cols if c["source"].get("filter") == {"scene": "12A"}]
        ck("POST /api/collections/per {by: scene} made the per-scene collection", len(per) == 1 and per[0]["count"] == 2, str(cols))
        ck("the page says what it made and offers Undo", "made 1 collection, one per scene" in pg.inner_text("#undo").lower(), pg.inner_text("#undo")); pg.click("#undo button"); settle(pg, 900)
        ck("Undo removed it again (real delete)", not [c for c in api("/collections") if c["source"].get("filter") == {"scene": "12A"}], str(api("/collections")))
        sid = api("/collections")[0]["id"]; colclick(pg, "#colp [data-coldel='%s']" % sid); settle(pg, 900)
        ck("the delete is soft (listed only with ?deleted=1) and the list shrank", not api("/collections") and any(c.get("deleted") for c in api("/collections?deleted=1")))
        pg.click("#undo button"); settle(pg, 900); ck("Undo = the real restore route", len(api("/collections")) == 1 and "12A" in ct(pg))
        if SHOTS:
            pg.screenshot(path=os.path.join(SHOTS, "real-collections-dark-1440.png"))
        # selection bar + drawer against the real bulk route
        closecol(pg)      # ct(pg) above left the Collections drawer open; its scrim sits over the clip cards (since eeb5415 Collections are a drawer)
        pg.locator(".cc.vid >> nth=0 >> .cc-sel input").check(); pg.locator(".cs >> nth=0 >> .cs-ck input").check(); settle(pg, 300)
        pg.click("#selbar >> text=Set fields..."); pg.wait_for_selector(".sd.on"); pg.fill("[data-b=take]", "7"); pg.click("#seldrw [data-bapply]"); settle(pg, 900)
        lib = api("/library")["clips"]; ck("bulk apply went through the real /api/clip/fields/bulk to both selected clips", sum(1 for c in lib if (c["user"].get("take") or {}).get("v") == "7") == 2, str([c["user"] for c in lib]))
        pg.keyboard.press("Escape"); settle(pg, 300); pg.click("#selbar >> text=Clear"); settle(pg, 300)
        # sound B on real rows
        settle(pg, 300)
        ck("option B on real rows: the linked sound sits in a stack under its video, the loose one is its own card", pg.locator(".cc-stack .cs").count() == 1 and pg.locator(".cc-stack").count() == 1 and pg.locator(".cc").count() == 3, "%d %d" % (pg.locator(".cc-stack .cs").count(), pg.locator(".cc").count()))
        pg.click("[data-fold='0']"); settle(pg, 700)
        ck("B open = a video card's size (real rows)", abs(pg.evaluate("document.querySelector('.cs').getBoundingClientRect().height") - pg.evaluate("document.querySelector('.cc-stack .vid').getBoundingClientRect().height")) < 1.1)
        if SHOTS:
            pg.screenshot(path=os.path.join(SHOTS, "real-soundB-open-dark-1440.png"))
        # has_audio + manual link against the real routes
        lib = api("/library")["clips"]; ck("real library rows (and collection rows) carry has_audio", all("has_audio" in c for c in lib) and all("has_audio" in c for c in api("/collections/%s/clips" % api("/collections")[0]["id"])["clips"]))
        lo = ".cc[data-k$='SLOOSE.WAV']"; pg.click(lo + " >> text=Details"); pg.wait_for_selector(".drw.on"); settle(pg, 500)
        pg.click("#dk-link [data-lkopen]"); pg.wait_for_selector(".lk-it", timeout=8000); settle(pg, 300)
        ck("real picker lists the project's video", pg.locator(".lk-it").count() == 1, str(pg.locator(".lk-it").count()))
        pg.click(".lk-it >> nth=0"); settle(pg, 1500)
        sl = [c for c in api("/library")["clips"] if c["rel"].endswith("SLOOSE.WAV")][0]
        ck("real POST /api/sync/pair made a locked pair", bool(sl["link"]["links"]) and sl["link"].get("locked"), str(sl["link"])[:200])
        ck("the loose sound moved under its video, folded", pg.evaluate("(() => { const c = document.querySelector(\"[data-k$='SLOOSE.WAV']\"); return !!c.closest('.cc-stack') && c.classList.contains('cs'); })()"))
        pg.click("#undo button"); settle(pg, 1500)
        sl = [c for c in api("/library")["clips"] if c["rel"].endswith("SLOOSE.WAV")][0]
        ck("Undo = real /api/sync/unpair: the sound is loose again", not sl["link"]["links"], str(sl["link"])[:200])
        # NLE icons: real
        ic = api("/nle/icons"); have = [k for k, u in ic.items() if u]
        ck("GET /api/nle/icons answers {resolve, premiere, avid, fcp}", set(ic) == {"resolve", "premiere", "avid", "fcp"}, str(ic))
        pg.click('.tab[data-v="reports"]'); pg.wait_for_selector("#nle-open", timeout=10000); settle(pg, 600)
        ck("Export to NLE button shows exactly the icons the server found", pg.locator("#nle-open .nle-bic img").count() == len(have), "%s vs %s" % (pg.locator("#nle-open .nle-bic img").count(), have))
        pg.click("#nle-open"); pg.wait_for_selector(".nle-tiles", timeout=10000); settle(pg, 900)
        tiles = {k: pg.locator(".nle.%s img.nle-ic" % c).count() for k, c in (("resolve", "rsv"), ("premiere", "pr"), ("avid", "avid"), ("fcp", "fcp"))}
        ck("tiles: a real icon where the app is installed, the glyph where not", all((tiles[k] == 1) == bool(ic[k]) for k in tiles), "%s %s" % (tiles, ic))
        ck("the real PNGs load (served by /api/nle/icons/<name>.png)", pg.evaluate("[...document.querySelectorAll('.nle-ic')].every(i => i.complete && i.naturalWidth > 0)") and bool(have))
        if SHOTS:
            pg.screenshot(path=os.path.join(SHOTS, "real-nle-icons-dark-1440.png"))
        pg.keyboard.press("Escape")
        ck("no console error in the whole real run", not r.errs, str(r.errs[:5])); ck("no native dialog", not r.dialogs, str(r.dialogs))
        out["ok"] = not R["fail"]
    finally:
        r.close()
    out.update(passed=R["pass"], failed=len(R["fail"]), fails=R["fail"])
    print(json.dumps(out, indent=1))
    sys.exit(0 if out["ok"] else 1)


if __name__ == "__main__":
    main()
