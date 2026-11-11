'use strict';
/* RAIL ORDER (feat/rail-reorder). The left rail tabs (the bottom bar on a phone) in the order the person chose, and Settings > Layout.
   Works on WHATEVER tabs are in #tabs: nothing here lists the tabs. A tab that is added later (a new page) is found by a MutationObserver and takes the place it was built in
   (right after the tab before it), unless the saved order already names it. A saved id with no tab (a removed page) is ignored.
   Move a tab: drag it (mouse / pen at once, touch after a 0.4 s hold); focus it and press Option+Arrow (Home / End: first / last); or right-click it (Shift+F10 / the Menu key) for
   "Move up / down / to top / to bottom". The same arrows are in Settings > Layout, which also holds "Reset tab order" and "Reset section order".
   Nothing jumps: the dragged tab stays in its slot as a dashed placeholder while a copy follows the pointer; the others slide (Web Animations, off under reduced motion).
   Order is kept per Mac and per macOS user (ui/layoutstore.js), never replicated. Settings can be moved but never hidden: every tab is always in the rail or, on a phone, in the More sheet.
   Phone: the first PHONE_SLOTS tabs of the order are the bar, the rest go to the More sheet in the same order (data-ov, read by shell.js and the CSS).
   Uses $, $$, S, show, VIEWS, SUBS, SUBLABEL, TABOF, esc, toast (app.js), DITLayout. */
(() => {
  const nav = document.getElementById('tabs'); if (!nav || !window.DITLayout) return;
  const PHONE_SLOTS = 4, HINT = 'Move this tab: hold Option and press an arrow key, or open its context menu.';
  const more = document.getElementById('tab-more');
  const reduce = () => { try { return matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) { return false; } };
  const tabs = () => [...nav.querySelectorAll(':scope > .tab:not(.tab-more)')];
  const idOf = (t) => t.dataset.v, label = (t) => ((t.querySelector('.tl') || t).textContent || '').trim();
  const vertical = () => { try { return getComputedStyle(nav).flexDirection.startsWith('column'); } catch (e) { return true; } };
  let DEF = [], busy = false, dragging = false;

  /* ---- live region + hint (screen readers) ---- */
  const live = document.createElement('div'); live.id = 'rr-live'; live.className = 'sr'; live.setAttribute('role', 'status'); live.setAttribute('aria-live', 'polite'); document.body.appendChild(live);
  const hint = document.createElement('span'); hint.id = 'rr-hint'; hint.className = 'sr'; hint.textContent = HINT; document.body.appendChild(hint);
  const say = (t) => { live.textContent = ''; setTimeout(() => { live.textContent = t; }, 30); };

  /* ---- the order ---- */
  function learn() {
    const cur = tabs().map(idOf);
    cur.forEach((id, i) => {
      if (DEF.includes(id)) return;
      const prev = cur.slice(0, i).reverse().find((p) => DEF.includes(p));
      if (prev === undefined) DEF.unshift(id); else DEF.splice(DEF.indexOf(prev) + 1, 0, id);
    });
    tabs().forEach((t) => { if (!t.hasAttribute('aria-describedby')) { t.setAttribute('aria-describedby', 'rr-hint'); t.setAttribute('aria-keyshortcuts', 'Alt+ArrowUp Alt+ArrowDown Alt+ArrowLeft Alt+ArrowRight'); } });
  }
  function effective() {
    const have = tabs().map(idOf), out = [];
    DITLayout.get('rail').forEach((id) => { if (have.includes(id) && !out.includes(id)) out.push(id); });
    DEF.filter((id) => have.includes(id) && !out.includes(id)).forEach((id) => {
      const prev = DEF.slice(0, DEF.indexOf(id)).reverse().find((p) => out.includes(p));
      if (prev === undefined) out.unshift(id); else out.splice(out.indexOf(prev) + 1, 0, id);
    });
    return out;
  }
  function markOverflow() {
    tabs().forEach((t, i) => { const ov = i >= PHONE_SLOTS; if (t.hasAttribute('data-ov') !== ov) { if (ov) t.setAttribute('data-ov', '1'); else t.removeAttribute('data-ov'); } });
  }
  function reorderDom(ids) {
    const m = new Map(tabs().map((t) => [idOf(t), t])), fe = document.activeElement;
    ids.forEach((id) => { const t = m.get(id); if (t) nav.insertBefore(t, more || null); });
    if (fe && fe !== document.activeElement && nav.contains(fe)) fe.focus({ preventScroll: true });
  }
  function flip(fn) {                                                  /* run fn (which changes the DOM order) and slide every tab from where it was to where it is */
    const before = new Map(tabs().map((t) => [t, t.getBoundingClientRect()]));
    fn();
    if (reduce()) return;
    tabs().forEach((t) => {
      const a = before.get(t), b = t.getBoundingClientRect(); if (!a || !b.width || !a.width) return;
      const dx = a.left - b.left, dy = a.top - b.top; if (!dx && !dy) return;
      try { t.animate([{ transform: `translate(${dx}px,${dy}px)` }, { transform: 'none' }], { duration: 180, easing: 'cubic-bezier(.2,.7,.2,1)' }); } catch (e) {}
    });
  }
  function apply() {
    if (busy || dragging) return; busy = true;
    try { learn(); const want = effective(); if (want.join() !== tabs().map(idOf).join()) reorderDom(want); markOverflow(); } finally { busy = false; }
  }
  const changed = () => document.dispatchEvent(new CustomEvent('dit-rail-order', { detail: { order: tabs().map(idOf) } }));
  function commit(ids) { DITLayout.set('rail', ids); markOverflow(); changed(); }

  /* ---- move one tab ---- */
  function move(t, to, quiet) {
    const list = tabs(), from = list.indexOf(t), n = list.length; if (from < 0) return false;
    to = Math.max(0, Math.min(n - 1, to));
    if (to === from) { if (!quiet) say(label(t) + ' is already ' + (to === 0 ? 'first' : 'last')); return false; }
    const ids = list.map(idOf); ids.splice(from, 1); ids.splice(to, 0, idOf(t));
    flip(() => reorderDom(ids)); commit(ids);
    if (!quiet) say(label(t) + ' moved to place ' + (to + 1) + ' of ' + n);
    return true;
  }
  function resetOrder() {
    const was = DITLayout.isCustom('rail'); DITLayout.reset('rail');
    flip(() => reorderDom(effective())); markOverflow(); changed(); say(was ? 'Tab order reset' : 'Tab order is already the default');
    return was;
  }

  /* ---- keyboard: Option + arrows on a focused tab ---- */
  nav.addEventListener('keydown', (e) => {
    if (!e.altKey || e.ctrlKey || e.metaKey) return;
    const t = e.target.closest && e.target.closest('.tab:not(.tab-more)'); if (!t) return;
    const k = e.key; if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(k)) return;
    e.preventDefault(); e.stopPropagation();                           /* the rail's own Arrow handler (app.js) must not also move the focus */
    const i = tabs().indexOf(t), n = tabs().length;
    move(t, k === 'Home' ? 0 : k === 'End' ? n - 1 : i + (/Up|Left/.test(k) ? -1 : 1));
    t.focus({ preventScroll: true });
  }, true);

  /* ---- right-click menu ---- */
  let menu = null, menuFor = null;
  function closeMenu(refocus) { if (!menu) return; menu.remove(); menu = null; if (refocus && menuFor) menuFor.focus({ preventScroll: true }); menuFor = null; }
  function openMenu(t, x, y) {
    closeMenu(); menuFor = t; const list = tabs(), i = list.indexOf(t), n = list.length, v = vertical();
    const items = [['Move ' + (v ? 'up' : 'left'), () => move(t, i - 1), i === 0], ['Move ' + (v ? 'down' : 'right'), () => move(t, i + 1), i === n - 1], ['Move to ' + (v ? 'top' : 'start'), () => move(t, 0), i === 0], ['Move to ' + (v ? 'bottom' : 'end'), () => move(t, n - 1), i === n - 1], ['Reset tab order', resetOrder, false]];
    menu = document.createElement('div'); menu.id = 'rr-menu'; menu.className = 'rr-menu'; menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'Move ' + label(t));
    items.forEach(([text, fn, off]) => { const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.textContent = text; if (off) { b.disabled = true; } b.addEventListener('click', () => { const f = menuFor; closeMenu(false); fn(); if (f) f.focus({ preventScroll: true }); }); menu.appendChild(b); });
    document.body.appendChild(menu);
    const r = menu.getBoundingClientRect(); menu.style.left = Math.max(4, Math.min(x, innerWidth - r.width - 4)) + 'px'; menu.style.top = Math.max(4, Math.min(y, innerHeight - r.height - 4)) + 'px';
    const first = [...menu.querySelectorAll('button:not(:disabled)')][0]; if (first) first.focus();
  }
  nav.addEventListener('contextmenu', (e) => {
    const t = e.target.closest && e.target.closest('.tab:not(.tab-more)'); if (!t) return;
    e.preventDefault(); const r = t.getBoundingClientRect(), kb = e.clientX === 0 && e.clientY === 0;
    openMenu(t, kb ? r.right : e.clientX, kb ? r.top : e.clientY);
  });
  document.addEventListener('keydown', (e) => {
    if (!menu || !menu.contains(document.activeElement) && e.key !== 'Escape') return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(true); return; }
    if (e.key === 'Tab') { closeMenu(true); return; }
    if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return; e.preventDefault();
    const it = [...menu.querySelectorAll('button:not(:disabled)')], i = it.indexOf(document.activeElement);
    it[e.key === 'Home' ? 0 : e.key === 'End' ? it.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : it.length - 1)) % it.length].focus();
  }, true);
  document.addEventListener('mousedown', (e) => { if (menu && !e.target.closest('#rr-menu')) closeMenu(false); });
  addEventListener('resize', () => closeMenu(false)); addEventListener('blur', () => closeMenu(false));

  /* ---- pointer drag ---- */
  nav.addEventListener('pointerdown', (e) => {
    const t = e.target.closest && e.target.closest('.tab:not(.tab-more)'); if (!t || e.button > 0 || e.isPrimary === false) return;
    const touch = e.pointerType === 'touch', x0 = e.clientX, y0 = e.clientY; let on = false, hold = null, ghost = null, gx = 0, gy = 0, startIds = null, lastX = x0, lastY = y0;
    const visible = () => tabs().filter((x) => x.getClientRects().length);
    const place = () => {                                              /* where the placeholder belongs now: after every other visible tab whose centre the pointer has passed */
      const v = vertical(), p = v ? lastY : lastX, others = visible().filter((x) => x !== t);
      const k = others.filter((x) => { const r = x.getBoundingClientRect(); return (v ? r.top + r.height / 2 : r.left + r.width / 2) < p; }).length;
      const cur = visible(), from = cur.indexOf(t); if (k === from) return;
      const ref = others[k] || null;                                   /* before the (k+1)th other tab, or after the last visible one */
      flip(() => { if (ref) nav.insertBefore(t, ref); else { const last = others[others.length - 1]; nav.insertBefore(t, last ? last.nextSibling : (more || null)); } });
    };
    const start = () => {
      on = true; dragging = true; startIds = tabs().map(idOf); document.body.classList.add('rr-sorting'); closeMenu(false);
      const r = t.getBoundingClientRect(); gx = x0 - r.left; gy = y0 - r.top;
      ghost = t.cloneNode(true); ghost.removeAttribute('id'); ghost.classList.add('rr-ghost'); ghost.setAttribute('aria-hidden', 'true'); ghost.removeAttribute('aria-describedby');
      ghost.style.width = r.width + 'px'; ghost.style.height = r.height + 'px'; document.body.appendChild(ghost); t.classList.add('rr-ph');
      say('Picked up ' + label(t) + '. Move it, then let go. Escape cancels.'); paint();
    };
    const paint = () => { if (ghost) ghost.style.transform = `translate(${lastX - gx}px,${lastY - gy}px)`; };
    const mv = (ev) => {
      lastX = ev.clientX; lastY = ev.clientY;
      if (!on) {
        const d = Math.hypot(lastX - x0, lastY - y0);
        if (touch) { if (d > 8) { clearTimeout(hold); cleanup(); } return; }
        if (d < 6) return; start();
      }
      ev.preventDefault(); place(); paint();
    };
    const end = (cancel) => {
      const was = on, ids = tabs().map(idOf); cleanup();                /* the order the placeholder reached, read BEFORE cleanup (it re-applies the saved order) */
      if (!was) return;
      if (cancel) { flip(() => reorderDom(startIds)); say('Cancelled'); }
      else { if (ids.join() !== startIds.join()) { commit(ids); say(label(t) + ' dropped at place ' + (ids.indexOf(idOf(t)) + 1) + ' of ' + ids.length); } else say(label(t) + ' put back'); }
      const swallow = (ev) => { ev.preventDefault(); ev.stopPropagation(); }; nav.addEventListener('click', swallow, true); setTimeout(() => nav.removeEventListener('click', swallow, true), 0);   /* the drop is not a click on the tab */
    };
    const up = () => end(false), cancel = () => end(true), key = (ev) => { if (ev.key === 'Escape' && on) { ev.preventDefault(); ev.stopPropagation(); end(true); } };
    function cleanup() {
      removeEventListener('pointermove', mv); removeEventListener('pointerup', up); removeEventListener('pointercancel', cancel); removeEventListener('keydown', key, true); clearTimeout(hold);
      if (on) { if (ghost) ghost.remove(); ghost = null; t.classList.remove('rr-ph'); document.body.classList.remove('rr-sorting'); dragging = false; on = false; }
    }
    addEventListener('pointermove', mv, { passive: false }); addEventListener('pointerup', up); addEventListener('pointercancel', cancel); addEventListener('keydown', key, true);
    if (touch) hold = setTimeout(() => { start(); }, 400);
  });
  document.addEventListener('selectstart', (e) => { if (document.body.classList.contains('rr-sorting')) e.preventDefault(); });

  /* ---- Settings > Layout ---- */
  if (typeof SUBS !== 'undefined' && !SUBS.settings.includes('layout')) { const i = SUBS.settings.indexOf('system'); SUBS.settings.splice(i < 0 ? SUBS.settings.length : i, 0, 'layout'); SUBLABEL.layout = 'Layout'; TABOF.layout = 'settings'; }
  async function viewLayout(focusKey) {
    const m = $('#main'); if (!m) return; const list = tabs(), n = list.length, who = DITLayout.user();
    const rows = list.map((t, i) => `<li class="rr-row" data-rr-id="${esc(idOf(t))}"><span class="rr-n" aria-hidden="true">${i + 1}</span>${(t.querySelector('.ic') || { outerHTML: '' }).outerHTML}<span class="rr-l">${esc(label(t))}${i >= PHONE_SLOTS ? ' <small class="muted">(More on a phone)</small>' : ''}</span>
      <button type="button" class="btn rr-b" data-rr-up="${esc(idOf(t))}" aria-label="Move ${esc(label(t))} up, now place ${i + 1} of ${n}" ${i === 0 ? 'disabled' : ''}>&#8593;</button>
      <button type="button" class="btn rr-b" data-rr-dn="${esc(idOf(t))}" aria-label="Move ${esc(label(t))} down, now place ${i + 1} of ${n}" ${i === n - 1 ? 'disabled' : ''}>&#8595;</button></li>`).join('');
    m.innerHTML = `<div class="panel rr-page"><h2 class="rr-h">Layout</h2>
      <p class="muted small">Your layout is kept for <b>${esc(who === '_' ? 'this user' : who)}</b> on this Mac. Each Mac and each user keeps their own; nothing is copied to the other Mac.</p>
      <h3 class="rr-h3" id="rr-t1">Tab order</h3>
      <p class="muted small">Drag a tab in the left bar, or focus it and hold Option while pressing an arrow key, or use the arrows here. Settings can move but is never hidden.</p>
      <ol class="rr-list" id="rr-list" aria-labelledby="rr-t1">${rows}</ol>
      <div class="row"><button type="button" class="btn" id="rr-reset-tabs">Reset tab order</button></div>
      <h3 class="rr-h3" id="rr-t2">Section order</h3>
      <p class="muted small">On Offload, Setup and Reports each section has a grip to drag; Arrow keys move it when the grip is focused.</p>
      <div class="row"><button type="button" class="btn" id="rr-reset-secs">Reset section order</button></div>
      <h3 class="rr-h3" id="rr-t4">Drive and card tiles</h3>
      <p class="muted small">On Offload, in Cards and drives, drag a tile by its grip, or focus the grip and press the Up and Down arrow keys. Mounted and not mounted drives move the same way.</p>
      <div class="row"><button type="button" class="btn" id="rr-reset-tiles">Reset tile order</button></div>
      <h3 class="rr-h3" id="rr-t3">Column widths</h3>
      <p class="muted small">Drag the right edge of a column heading in any list or table to change its width, or focus the edge and press the Left and Right arrow keys. Right-click a heading to reset that list.</p>
      <div class="row"><button type="button" class="btn" id="rr-reset-cols">Reset column widths</button></div>
      <p class="small rr-st" id="rr-st" role="status" aria-live="polite"></p></div>`;
    if (focusKey) {                                                    /* the repaint drops focus: put it back on the same button, or its twin when this one has just become disabled (first / last place) */
      let b = m.querySelector(focusKey);
      if (b && b.disabled) b = b.parentElement.querySelector('button:not(:disabled)');
      if (b) b.focus({ preventScroll: true });
    }
  }
  if (typeof VIEWS !== 'undefined') VIEWS.layout = () => viewLayout();
  const stat = (t) => { const s = document.getElementById('rr-st'); if (s) s.textContent = t; };
  document.addEventListener('click', (e) => {
    const up = e.target.closest && e.target.closest('[data-rr-up],[data-rr-dn]');
    if (up) {
      const id = up.dataset.rrUp || up.dataset.rrDn, t = tabs().find((x) => idOf(x) === id); if (!t) return;
      const i = tabs().indexOf(t); move(t, i + (up.hasAttribute('data-rr-up') ? -1 : 1), true);
      const j = tabs().indexOf(t); viewLayout((up.hasAttribute('data-rr-up') ? '[data-rr-up="' : '[data-rr-dn="') + id + '"]'); stat(label(t) + ' is now place ' + (j + 1) + ' of ' + tabs().length); return;
    }
    if (e.target.closest && e.target.closest('#rr-reset-tabs')) { const was = resetOrder(); viewLayout('#rr-reset-tabs'); stat(was ? 'Tab order reset.' : 'Tab order is already the default.'); return; }
    if (e.target.closest && e.target.closest('#rr-reset-cols')) {
      const was = window.DITColResize ? window.DITColResize.resetAll() : false; stat(was ? 'Column widths reset.' : 'Column widths are already the default.'); return;
    }
    if (e.target.closest && e.target.closest('#rr-reset-tiles')) {
      const was = DITLayout.isCustom('tiles'); DITLayout.reset('tiles'); S.order = []; try { localStorage.removeItem('dit-order'); } catch (x) {}
      stat(was ? 'Tile order reset.' : 'Tile order is already the default.'); return;
    }
    if (e.target.closest && e.target.closest('#rr-reset-secs')) {
      const was = DITLayout.isCustom('sections'); if (window.__sections) window.__sections.reset(); else DITLayout.reset('sections');
      stat(was ? 'Section order reset.' : 'Section order is already the default.'); return;
    }
  });
  document.addEventListener('dit-rail-order', () => { if (document.getElementById('rr-list') && typeof S !== 'undefined' && S.view === 'layout' && !document.activeElement.closest('#rr-list')) viewLayout(); });

  /* ---- start, and follow tabs that come and go ---- */
  new MutationObserver(() => { if (!busy && !dragging) apply(); }).observe(nav, { childList: true });
  document.addEventListener('dit-view', () => apply());
  document.addEventListener('visibilitychange', () => { if (!document.hidden) apply(); });
  /* the person (S.st.os_user) and a change made in another window arrive with /api/state, which has no event: look at the saved order twice a second, apply only when it differs (a string compare) */
  let sig = '';
  setInterval(() => {
    if (document.hidden || dragging || busy) return;
    const s = DITLayout.user() + '|' + JSON.stringify(DITLayout.get('rail')); if (s === sig) return; sig = s; apply();
  }, 500);
  window.__rail = { apply, order: () => tabs().map(idOf), move: (id, to) => { const t = tabs().find((x) => idOf(x) === id); return t ? move(t, to) : false; }, reset: resetOrder, defaults: () => DEF.slice(), slots: PHONE_SLOTS };
  apply();
})();
