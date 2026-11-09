'use strict';
/* Small shared helpers for the screens: an in-page dialog and a side drawer (a bottom sheet on a phone), both never a native confirm / alert / prompt, a one-sentence popover,
   "Undo" for an action done in the page, relative times and one status line. Esc closes the topmost layer only, Tab stays inside it, focus goes in and returns to what opened it,
   motion is off under prefers-reduced-motion (app.css). Classic script: uses $, $$, esc, toast from app.js. */
const KIT = (() => {
  const ago = (iso) => {
    const t = Date.parse(iso); if (!t) return '';
    const s = Math.max(0, Math.round((Date.now() - t) / 1000));
    return s < 60 ? 'just now' : s < 3600 ? Math.floor(s / 60) + ' min ago' : s < 86400 ? Math.floor(s / 3600) + ' h ago' : new Date(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  };
  /* a message in a host element: kind 'ok' | 'bad' | '' */
  const say = (host, text, kind) => { if (!host) return; host.hidden = !text; host.className = 'note ' + (kind || ''); host.textContent = text || ''; };
  /* Undo for something done in the page: the one shared message area (app.js undoMsg), 6 s, replaces any message before it */
  const undo = (text, fn) => undoMsg(text, fn);
  const FOCUSABLE = 'button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),a[href],summary,audio[controls],[tabindex]:not([tabindex="-1"])';
  let uid = 0;                  /* a fresh title id per layer, so a dialog over a drawer is named by its own title */
  const layers = [];            /* the open dialogs and drawers, top last: only the top one answers Esc and Tab */
  const reduced = () => matchMedia('(prefers-reduced-motion:reduce)').matches;
  function trap(el, e) {
    const f = $$(FOCUSABLE, el).filter((x) => x.offsetParent !== null); if (!f.length) { e.preventDefault(); return; }
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === first || !el.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (document.activeElement === last || !el.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
  }
  /* dialog({title, html, wide, onclose, onesc}) -> {el, body, close}. Esc and the backdrop close it; Tab stays inside; focus returns to what opened it. */
  function dialog(o) {
    const back = document.activeElement, tid = 'dlg-t' + (++uid);
    const bg = document.createElement('div'); bg.className = 'dlg-bg';
    bg.innerHTML = `<div class="dlg ${o.wide ? 'wide' : ''}" role="dialog" aria-modal="true" aria-labelledby="${tid}"><div class="dlg-pin"><button type="button" class="btn ghost" data-dlg-x aria-label="Close">&times;</button></div><header><h2 id="${tid}">${esc(o.title)}</h2></header><div class="dlg-body">${o.html || ''}</div></div>`;
    document.body.appendChild(bg);
    const el = bg.firstElementChild, me = { el };
    const close = () => { const i = layers.indexOf(me); if (i < 0) return; layers.splice(i, 1); document.removeEventListener('keydown', key, true); bg.remove(); if (o.onclose) o.onclose(); if (back && back.focus && document.contains(back)) back.focus(); };
    const key = (e) => {
      if (layers[layers.length - 1] !== me) return;
      if (e.key === 'Escape') { if (o.onesc && o.onesc(e)) { e.stopPropagation(); e.preventDefault(); return; } e.stopPropagation(); e.preventDefault(); close(); return; }      /* onesc: the dialog may use Esc itself first (cancel an inline edit) */
      if (e.key === 'Tab') trap(el, e);
    };
    layers.push(me); document.addEventListener('keydown', key, true);
    bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(); });
    $('[data-dlg-x]', el).addEventListener('click', close);
    const first = $('input,select,textarea,button:not([data-dlg-x])', el); if (first) first.focus(); else $('[data-dlg-x]', el).focus();
    return { el, body: $('.dlg-body', el), close };
  }
  /* drawer({title, sub, html, foot, onclose}) -> {el, body, close, set}: 480 px from the right on a desktop, a bottom sheet with a grab handle on a phone.
     The scrim fades, the panel slides 260 ms. Esc or a click on the scrim closes it. Opening a second drawer replaces the first. */
  function drawer(o) {
    layers.filter((l) => l.drawer).forEach((l) => l.close(true));
    const back = document.activeElement, tid = 'drw-t' + (++uid);
    const root = document.createElement('div'); root.className = 'drw';
    root.innerHTML = `<div class="drw-scrim" data-drw-x></div><aside class="drw-panel" role="dialog" aria-modal="true" aria-labelledby="${tid}"><span class="drw-grab" data-drw-x aria-hidden="true"></span>
      <header><div class="drw-head"><h2 id="${tid}">${esc(o.title || '')}</h2><div class="small muted" data-drw-sub>${o.sub || ''}</div></div><button type="button" class="btn ghost" data-drw-x aria-label="Close">&times;</button></header>
      <div class="drw-body">${o.html || ''}</div>${o.foot ? `<footer>${o.foot}</footer>` : ''}</aside>`;
    document.body.appendChild(root);
    const el = $('.drw-panel', root), me = { el, drawer: true };
    let gone = false;
    const close = (silent) => {
      if (gone) return; gone = true; const i = layers.indexOf(me); if (i >= 0) layers.splice(i, 1); document.removeEventListener('keydown', key, true);
      root.classList.remove('on'); const fin = () => { root.remove(); };
      if (reduced() || silent === true) fin(); else setTimeout(fin, 270);
      if (o.onclose) o.onclose(); if (silent !== true && back && back.focus && document.contains(back)) back.focus();
    };
    me.close = close;
    const key = (e) => {
      if (layers[layers.length - 1] !== me) return;
      if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); close(); return; }
      if (e.key === 'Tab') trap(el, e);
    };
    layers.push(me); document.addEventListener('keydown', key, true);
    root.addEventListener('click', (e) => { if (e.target.closest('[data-drw-x]')) close(); });
    requestAnimationFrame(() => { root.classList.add('on'); });
    const x = $('header [data-drw-x]', el); if (x) x.focus();
    return { el, body: $('.drw-body', el), close, set: (html) => { $('.drw-body', el).innerHTML = html; }, sub: (t) => { $('[data-drw-sub]', el).innerHTML = t; } };
  }
  /* pop(anchor, html) -> close(): a 260 px note next to a chip that says in one sentence what it means. A click elsewhere or Esc closes it. */
  let pp = null;
  function pop(anchor, html) {
    if (pp) pp();
    const n = document.createElement('div'); n.className = 'pop'; n.setAttribute('role', 'note'); n.innerHTML = html; document.body.appendChild(n);
    const r = anchor.getBoundingClientRect(); n.style.top = Math.min(innerHeight - n.offsetHeight - 8, r.bottom + 6) + 'px'; n.style.left = Math.max(8, Math.min(innerWidth - n.offsetWidth - 8, r.left)) + 'px';
    const off = (e) => { if (e.type === 'keydown' ? e.key === 'Escape' : !n.contains(e.target)) close(); };
    const close = () => { n.remove(); document.removeEventListener('mousedown', off, true); document.removeEventListener('keydown', off, true); pp = null; };
    setTimeout(() => { document.addEventListener('mousedown', off, true); document.addEventListener('keydown', off, true); }, 0);
    pp = close; return close;
  }
  return { ago, say, undo, dialog, drawer, pop, layers };
})();
