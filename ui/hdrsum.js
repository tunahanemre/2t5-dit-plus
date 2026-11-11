'use strict';
/* Header summary (fix/users-go-tiles-speed, 2026-11-11): while any offload runs, the empty middle of the header says what it is doing:
     one job   "Untitled · Copy · 41% · 21.7 MB/s · ETA 3:12"
     2+ jobs   "2 copies · 41% · ETA 4:05"   (the slowest ETA)        phone: "41% · 4:05"
   Source: the cards of the same /api/state the page already has (its server-sent updates); this file asks for nothing. Hidden when nothing runs, and hidden on the Offload tab
   (the panel is right there). Text changes at most once a second; the screen-reader line (aria-live polite) at most every 15 s. A click opens Offload scrolled to the card.
   Uses S, $, show (app.js). Called by app.js after every state update: window.DITHdrSum.update(state). */
(() => {
  const PH = { copy: 'Copy', verify: 'Verify', mhl: 'MHL', metadata: 'Metadata', thumbs: 'Thumbnails', reports: 'Reports' };
  let el = null, live = null, lastPaint = 0, lastSay = 0, sayKey = '', pendingT = 0, cur = null;
  const mbs = (b) => (b == null ? '-' : (b / 1e6 >= 100 ? Math.round(b / 1e6) : (b / 1e6).toFixed(1)) + ' MB/s');
  const t = (s) => (s == null ? '-' : s < 60 ? Math.round(s) + ' s' : s < 3600 ? Math.floor(s / 60) + ':' + String(Math.round(s) % 60).padStart(2, '0') + ' min' : Math.floor(s / 3600) + ' h ' + Math.floor(s % 3600 / 60) + ' min');
  const tt = (s) => (s == null ? '-' : s < 60 ? Math.round(s) + ' s' : s < 3600 ? Math.round(s / 60) + ' min' : (s / 3600).toFixed(1) + ' h');
  function mount() {
    if (el) return el;
    const grow = document.querySelector('header.top > .grow'); if (!grow) return null;
    el = document.createElement('button'); el.type = 'button'; el.className = 'hsum'; el.id = 'hsum'; el.hidden = true;
    el.innerHTML = '<span class="hs-full"></span><span class="hs-tiny"></span>';
    grow.insertAdjacentElement('beforebegin', el);
    live = document.createElement('span'); live.className = 'hs-live'; live.setAttribute('aria-live', 'polite'); live.setAttribute('role', 'status'); el.insertAdjacentElement('afterend', live);
    el.addEventListener('click', go);
    return el;
  }
  function go() {
    const key = cur && cur.key;
    const after = () => { const p = document.querySelector('section.lv[data-job="' + (cur && cur.job_id) + '"]') || document.querySelector('#livemain section.lv:not(.fin-ok):not(.fin-bad)'); if (p) p.scrollIntoView({ block: 'start' }); };
    if (typeof show === 'function' && S.view !== 'offload') { Promise.resolve(show('offload')).then(() => setTimeout(after, 60)); } else after();
    void key;
  }
  function running(st) { return ((st && st.cards) || []).filter((c) => c.progress && !c.safe && c.state !== 'done'); }
  function text(r) {
    if (r.length === 1) {
      const c = r[0], p = c.progress;
      return { full: `${c.name || 'Card'} · ${PH[p.phase] || p.phase || ''} · ${Math.round(p.frac * 100)}% · ${mbs(p.speed)} · ETA ${t(p.eta)}`, tiny: `${Math.round(p.frac * 100)}% · ${tt(p.eta)}` };
    }
    const avg = Math.round(r.reduce((a, c) => a + c.progress.frac, 0) / r.length * 100), etas = r.map((c) => c.progress.eta).filter((x) => x != null), slow = etas.length ? Math.max(...etas) : null;
    return { full: `${r.length} copies · ${avg}% · ETA ${t(slow)}`, tiny: `${avg}% · ${tt(slow)}` };
  }
  function paint() {
    pendingT = 0; lastPaint = Date.now();
    const b = mount(); if (!b) return;
    const r = running(S && S.st);
    if (!r.length) { b.hidden = true; cur = null; return; }
    cur = r[0]; const x = text(r);
    b.hidden = false;
    b.firstChild.textContent = x.full; b.lastChild.textContent = x.tiny;
    b.setAttribute('aria-label', 'Offload running: ' + x.full + '. Press to open it');
    b.title = x.full;
    const k = r.length + ':' + r.map((c) => c.key).join(',');
    if (Date.now() - lastSay > 15000 || k !== sayKey) { sayKey = k; lastSay = Date.now(); live.textContent = 'Offload: ' + x.full; }
  }
  function update() {
    const wait = 1000 - (Date.now() - lastPaint);
    if (wait <= 0) paint(); else if (!pendingT) pendingT = setTimeout(paint, wait);
  }
  window.DITHdrSum = { update, text, running };
})();
