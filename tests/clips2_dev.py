"""Quick look while building: opens Clips in the grid and writes screenshots. usage: ~/.pyenv/shims/python3 tests/clips2_dev.py OUT_DIR [width] [theme] [snd a|b] [select]"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clips2_rig import Rig
out = sys.argv[1]; w = int(sys.argv[2]) if len(sys.argv) > 2 else 1440; theme = sys.argv[3] if len(sys.argv) > 3 else "dark"; snd = sys.argv[4] if len(sys.argv) > 4 else "a"; sel = len(sys.argv) > 5
os.makedirs(out, exist_ok=True)
r = Rig()
try:
    r.browser()
    pg = r.page(w, 900 if w > 600 else 844, theme)
    pg.add_init_script("localStorage.setItem('dit-sndcards','%s')" % snd)
    pg.reload(); pg.wait_for_selector(".tab"); r.boot_done(pg)
    r.open_clips(pg); time.sleep(1.0)
    if sel:
        pg.locator(".cc >> nth=0 >> .cc-sel input").check(); time.sleep(0.5)
        print(pg.evaluate("(() => { const b = document.getElementById('selbar'); const cs = getComputedStyle(b); const r = b.getBoundingClientRect(); const l = document.querySelector('.lib-bar').getBoundingClientRect(); return [cs.position, cs.display, r.top, r.height, l.top, l.height]; })()"))
        pg.screenshot(path=os.path.join(out, "dev-sel-%s-%s-%d.png" % (snd, theme, w)))
        pg.evaluate("window.__n=0; new MutationObserver(m=>{m.forEach(x=>{x.addedNodes.forEach(n=>{if(n.id==='seldrw')window.__n++}); x.removedNodes.forEach(n=>{if(n.id==='seldrw'){window.__n+=100; console.error(new Error('removed').stack)}})})}).observe(document.body,{childList:true})"); pg.click("#selbar >> text=Set fields..."); time.sleep(0.8); print('mut', pg.evaluate('window.__n'))
        print(pg.evaluate("document.querySelectorAll('#seldrw').length"))
    pg.screenshot(path=os.path.join(out, "dev-%s-%s-%d.png" % (snd, theme, w)))
    print("errors:", r.errs, "dialogs:", r.dialogs)
finally:
    r.close()
