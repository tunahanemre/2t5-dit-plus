'use strict';
/* User-orderable sections on Offload, Reports and Setup.
   A section is a heading group (h2.sec and what follows it), a running-job panel, or one of the three parts of a job panel (Numbers, Steps, Disks).
   - Order is data, not DOM moves: it becomes an inline CSS `order` on the grid items of #main (a 12-column grid, sections span 6 or 12 of it), so the app's own repaint
     (innerHTML, the live job at 5 Hz) never loses it and the same order reflows at 1440, 768 and 390 (one column on a phone). Unlisted / new sections go last.
   - Drag by the grip (4 px threshold), or focus the grip and press Arrow keys / Home / End. A one-line message says where it went. "Reset section order" is in Settings > Layout (no strip on the page).
   - Where it is kept (feat/rail-reorder): ui/layoutstore.js, per Mac and per macOS user, never replicated. The older order of this Mac (setting ui_order / localStorage 'dit-sec-order') is the starting point.
   Uses $, S, toast, window.DITLayout. */
(() => {
  const ON = new Set(['offload', 'project', 'setup', 'reports']);
  const LAY = () => window.DITLayout;                                /* ui/layoutstore.js: per Mac and per user, never replicated */
  let ORD = LAY() ? LAY().get('sections') : {};
  let busy = false, ghost = null;
  const view = () => (typeof S !== 'undefined' && S.view) || 'offload';
  function save() { if (LAY()) LAY().set('sections', ORD); }
  function pull() {                                                  /* this person changed the order in another window (or the user became known): take it, unless this one is mid-drag */
    if (!LAY() || document.body.classList.contains('sorting')) return false;
    const r = LAY().get('sections');
    if (JSON.stringify(r) === JSON.stringify(ORD)) return false;
    ORD = r; return true;
  }
  const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const GRIP = (what) => `<button type="button" class="sgrip" data-sgrip aria-label="Move ${what}. Drag, or press the Arrow keys" title="Drag to move"><i></i><i></i><i></i><i></i><i></i><i></i></button>`;
  const isHost = (n) => n.id && /-host$/.test(n.id) && n.id !== 'rep-host';
  /* the elements that are grid items of #main: its children, looking through the display:contents containers */
  function items(root) { const out = []; [...root.children].forEach((k) => { if (k.id === 'livemain' || isHost(k)) out.push(...items(k)); else out.push(k); }); return out; }
  const label = (n) => { const h = n.querySelector(':scope > h2.sec'); return h ? h.textContent.trim() : n.dataset.label || n.dataset.sec; };

  function wrapGroups(cont, scope) {
    if (!cont) return;
    const kids = [...cont.children]; let runN = 0;
    cont.querySelectorAll(':scope > section.lv[data-sec^="running"]').forEach(() => runN++);
    for (let i = 0; i < kids.length; i++) {
      const k = kids[i];
      if (k.dataset && k.dataset.sec) continue;
      if (k.matches('h2.sec')) {
        const w = document.createElement('section'); w.className = 'sx'; cont.insertBefore(w, k); w.appendChild(k);
        let j = i + 1; while (j < kids.length && !kids[j].matches('h2.sec') && !kids[j].dataset.sec && !kids[j].matches('section.lv:not(.fin-ok):not(.fin-bad)')) { w.appendChild(kids[j]); j++; }
        i = j - 1; const id = slug(k.textContent.replace(/\s+/g, ' ')); w.dataset.sec = id; w.dataset.scope = scope;
        k.insertAdjacentHTML('afterbegin', GRIP(k.textContent.replace(/\s+/g, ' ').trim()));
      } else if (k.matches('section.lv') && !k.matches('.fin-bad,.fin-ok')) {
        runN++; k.dataset.sec = runN > 1 ? 'running-' + runN : 'running'; k.dataset.scope = scope; k.dataset.label = 'Running job' + (runN > 1 ? ' ' + runN : '');
        const hd = k.querySelector(':scope > .lvh'); if (hd) hd.insertAdjacentHTML('beforeend', GRIP('the running job')); else k.insertAdjacentHTML('afterbegin', GRIP('the running job'));      /* in the header line, never over the panel */
      }
    }
  }
  function jobParts() {
    document.querySelectorAll('section.lv[data-sec^="running"]').forEach((lv) => {
      [['.numbers', 'numbers', 'Numbers'], ['.phases', 'phases', 'Steps'], ['.dks', 'disks', 'Disks']].forEach(([sel, id, lab]) => {
        const n = lv.querySelector(':scope > ' + sel); if (!n || n.dataset.sec) return;
        n.dataset.sec = id; n.dataset.scope = 'job'; n.dataset.label = lab; n.insertAdjacentHTML('afterbegin', GRIP(lab.toLowerCase()).replace('class="sgrip"', 'class="sgrip mini"'));
      });
    });
  }
  /* rank of a section in a scope = index in the stored list; the ones not listed (new) come after, in page order */
  function ranked(list, nodes) {
    const known = list || [], r = new Map(); let extra = 0;
    nodes.forEach((n) => { const i = known.indexOf(n.dataset.sec); r.set(n, i >= 0 ? (i + 1) * 10 : (known.length + 1 + extra++) * 10); });
    return r;
  }
  function applyOrder() {
    const v = view(), m = $('#main'); if (!m) return;
    const its = items(m), list = ORD[v];
    if (!list || !list.length) its.forEach((n) => { if (n.style) n.style.order = ''; });
    else {
      const rk = ranked(list, its.filter((n) => n.dataset && n.dataset.sec && n.dataset.scope === v)); let last = -1;
      its.forEach((n) => { if (rk.has(n)) { n.style.order = rk.get(n); last = rk.get(n); } else n.style.order = last; });
    }
    /* the running offload panel(s) are always the first thing on Offload: no stored order, no waiting card moves them down (the pinned strip comes before them) */
    if (v === 'offload') {
      let k = 0, f = 0;
      its.forEach((n) => { if (n.hasAttribute && n.hasAttribute('data-pin')) n.style.order = -50; else if (n.dataset && /^running/.test(n.dataset.sec || '') && n.dataset.scope === v) n.style.order = -40 + (k++); });
      /* a finished job keeps its own panel (the one that was running), right under the running ones, newest first: never behind a stored section order */
      its.forEach((n) => { if (n.matches && n.matches('section.lv[data-job][data-mode="fin"]')) n.style.order = -30 + (f++); });
    }
    document.querySelectorAll('section.lv[data-sec^="running"]').forEach((lv) => {
      const parts = [...lv.children].filter((c) => c.dataset && c.dataset.scope === 'job'), jl = ORD.job;
      if (!jl || !jl.length) { [...lv.children].forEach((c) => { c.style.order = ''; }); return; }
      const rk = ranked(jl, parts); let last = -1;
      [...lv.children].forEach((c) => { if (rk.has(c)) { c.style.order = rk.get(c); last = rk.get(c); } else c.style.order = last; });
    });
  }
  /* sections of a scope in their current visual order (for a job part: the parts of that one panel) */
  function visual(scope, within) {
    const nodes = scope === 'job' ? [...within.children].filter((c) => c.dataset && c.dataset.scope === 'job') : items($('#main')).filter((n) => n.dataset && n.dataset.sec && n.dataset.scope === scope);
    const rk = ranked(ORD[scope], nodes); return nodes.map((n, i) => [n, rk.get(n), i]).sort((a, b) => a[1] - b[1] || a[2] - b[2]).map((x) => x[0]);
  }
  /* no strip on the page any more: "Reset section order" lives in Settings > Layout (railorder.js) */
  function resetBar() { const m = $('#main'); const b = m && m.querySelector(':scope > .secbar'); if (b) b.remove(); }
  function decorate() {
    if (busy) return; busy = true;
    try {
      const m = $('#main'); if (!m) return; const v = view();
      if (!ON.has(v)) { m.classList.remove('has-secs'); return; }
      pull();
      m.classList.add('has-secs'); m.dataset.view = v;
      wrapGroups(m, v); wrapGroups(document.getElementById('livemain'), v); m.querySelectorAll('[id$="-host"]').forEach((h) => { if (isHost(h)) wrapGroups(h, v); });
      jobParts(); applyOrder(); resetBar();
    } finally { busy = false; }
  }
  new MutationObserver(() => { if (!busy) decorate(); }).observe(document.body, { childList: true, subtree: true });

  /* ---- move ---- */
  function moveTo(scope, sec, to) {
    const within = scope === 'job' ? sec.parentElement : null, list = visual(scope, within).map((n) => n.dataset.sec), from = list.indexOf(sec.dataset.sec); if (from < 0) return;
    list.splice(from, 1); list.splice(Math.max(0, Math.min(list.length, to)), 0, sec.dataset.sec); ORD[scope] = list; save(); applyOrder(); resetBar();
  }
  const say = (t) => { try { if (typeof toast === 'function') toast(t, 1800); } catch (e) {} };
  document.addEventListener('keydown', (e) => {
    const g = e.target.closest && e.target.closest('[data-sgrip]'); if (!g || !['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    e.preventDefault(); const sec = g.closest('[data-sec]'), scope = sec.dataset.scope, v = visual(scope, scope === 'job' ? sec.parentElement : null), i = v.indexOf(sec), n = v.length;
    const to = e.key === 'Home' ? 0 : e.key === 'End' ? n - 1 : i + (/Up|Left/.test(e.key) ? -1 : 1); if (to < 0 || to >= n || to === i) return;
    moveTo(scope, sec, to); say(label(sec) + ' moved to place ' + (to + 1) + ' of ' + n); const ng = sec.querySelector('[data-sgrip]'); if (ng) ng.focus({ preventScroll: true });
  });
  document.addEventListener('pointerdown', (e) => {
    const g = e.target.closest && e.target.closest('[data-sgrip]'); if (!g || e.button > 0) return;
    const sec = g.closest('[data-sec]'), scope = sec.dataset.scope, x0 = e.clientX, y0 = e.clientY, within = scope === 'job' ? sec.parentElement : null; let on = false, gx = 0, gy = 0;
    const r0 = sec.getBoundingClientRect(); gx = x0 - r0.left; gy = y0 - r0.top; document.body.classList.add('sorting');
    const mv = (ev) => {
      if (!on) { if (Math.hypot(ev.clientX - x0, ev.clientY - y0) < 4) return; on = true; sec.classList.add('lifted'); ghost = document.createElement('div'); ghost.className = 'sghost'; document.body.appendChild(ghost); }
      const others = visual(scope, within).filter((n) => n !== sec); let tgt = null, best = 1e9;
      others.forEach((n) => { const r = n.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2, inside = ev.clientX >= r.left && ev.clientX <= r.right && ev.clientY >= r.top && ev.clientY <= r.bottom, d = inside ? -1 : Math.hypot(ev.clientX - cx, ev.clientY - cy); if (d < best) { best = d; tgt = n; } });
      if (tgt) { const r = tgt.getBoundingClientRect(), after = ev.clientY > r.top + r.height / 2 && (r.width > innerWidth * .7 || ev.clientX > r.left + r.width / 2); const list = visual(scope, within), ti = list.indexOf(tgt), si = list.indexOf(sec); const to = after ? (si < ti ? ti : ti + 1) : (si < ti ? ti - 1 : ti); if (to !== si) moveTo(scope, sec, to); }
      sec.style.transform = ''; const n = sec.getBoundingClientRect(); sec.style.transform = `translate(${ev.clientX - gx - n.left}px,${ev.clientY - gy - n.top}px)`;
      ghost.style.cssText = `left:${n.left}px;top:${n.top}px;width:${n.width}px;height:${n.height}px`;
    };
    const up = () => {
      removeEventListener('pointermove', mv); removeEventListener('pointerup', up); removeEventListener('pointercancel', up);
      document.body.classList.remove('sorting');
      if (on) { sec.classList.remove('lifted'); sec.style.transform = ''; if (ghost) ghost.remove(); ghost = null; const n = visual(scope, within).indexOf(sec) + 1; say(label(sec) + ' is now number ' + n); }
      if (window.__live && window.__live.repaint) window.__live.repaint();
    };
    addEventListener('pointermove', mv); addEventListener('pointerup', up); addEventListener('pointercancel', up); e.preventDefault();
  });
  document.addEventListener('selectstart', (e) => { if (document.body.classList.contains('sorting')) e.preventDefault(); });
  window.__sections = { decorate, order: () => JSON.parse(JSON.stringify(ORD)), set: (scope, list) => { ORD[scope] = list; save(); applyOrder(); resetBar(); }, collapsed: (k) => (ORD.collapsed || []).indexOf(k) >= 0, setCollapsed: (k, on) => { const l = (ORD.collapsed || []).filter((x) => x !== k); if (on) l.push(k); ORD.collapsed = l; save(); }, reset: () => { ORD = { collapsed: ORD.collapsed || [] }; save(); applyOrder(); resetBar(); } };   /* reset: used by Settings > Layout */
  decorate();
})();
