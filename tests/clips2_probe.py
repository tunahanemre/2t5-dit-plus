"""Probe: does the Clips page rebuild itself after the first paint? Logs the number of cards and the library build count over time."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from clips2_rig import Rig
r = Rig()
try:
    r.browser()
    for th in ("dark", "light"):
        pg = r.page(1440, 900, th)
        pg.evaluate("(() => { window.__b = 0; window.__st = []; const m = document.getElementById('main'); const d = Object.getOwnPropertyDescriptor(Element.prototype, 'innerHTML'); Object.defineProperty(m, 'innerHTML', { set(v) { window.__b++; window.__st.push(new Error().stack.split('\\n').slice(2, 6).join(' <- ') + ' :: ' + String(v).slice(0, 40)); d.set.call(this, v); }, get() { return d.get.call(this); } }); })()")
        r.open_clips(pg)
        log = []
        for i in range(30):
            log.append(pg.evaluate("[document.querySelectorAll('.cc').length, window.__b]")); time.sleep(0.2)
        print(th, log[::3]); print(*pg.evaluate('window.__st'), sep='\n')
        pg.context.close()
finally:
    r.close()
