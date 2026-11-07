'use strict';
/* Small shared helpers for the round-5 screens: an in-page dialog (never a native confirm / alert / prompt), "Undo" for an action done in the page,
   relative times and one status line. Classic script: uses $, $$, esc, toast from app.js. */
const KIT = (() => {
  const ago = (iso) => {
    const t = Date.parse(iso); if (!t) return '';
    const s = Math.max(0, Math.round((Date.now() - t) / 1000));
    return s < 60 ? 'just now' : s < 3600 ? Math.floor(s / 60) + ' min ago' : s < 86400 ? Math.floor(s / 3600) + ' h ago' : new Date(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  };
  /* a message in a host element: kind 'ok' | 'bad' | '' */
  const say = (host, text, kind) => { if (!host) return; host.hidden = !text; host.className = 'note ' + (kind || ''); host.textContent = text || ''; };
  /* Undo for something done in the page: the bar is the same one the delete-with-Undo uses */
  let ut;
  const undo = (text, fn) => {
    const u = $('#undo'); u.hidden = false; u.innerHTML = `<span>${esc(text)}</span><button type="button" id="undo-go">Undo</button><button type="button" id="undo-x" aria-label="Dismiss">&times;</button>`;
    clearTimeout(ut); ut = setTimeout(() => { u.hidden = true; }, 30000);
    $('#undo-x').onclick = () => { u.hidden = true; };
    $('#undo-go').onclick = async () => { u.hidden = true; try { await fn(); toast('Undone'); } catch (e) { toast('Could not undo: ' + e.message, 5000); } };
  };
  /* dialog({title, html, wide, onclose}) -> {el, body, close}. Esc and the backdrop close it; Tab stays inside; focus returns to what opened it. */
  function dialog(o) {
    const back = document.activeElement;
    const bg = document.createElement('div'); bg.className = 'dlg-bg';
    bg.innerHTML = `<div class="dlg ${o.wide ? 'wide' : ''}" role="dialog" aria-modal="true" aria-labelledby="dlg-t"><header><h2 id="dlg-t">${esc(o.title)}</h2><button type="button" class="btn ghost" data-dlg-x aria-label="Close">&times;</button></header><div class="dlg-body">${o.html || ''}</div></div>`;
    document.body.appendChild(bg);
    const el = bg.firstElementChild;
    const close = () => { document.removeEventListener('keydown', key, true); bg.remove(); if (o.onclose) o.onclose(); if (back && back.focus) back.focus(); };
    const key = (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); close(); return; }
      if (e.key !== 'Tab') return;
      const f = $$('button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),a[href],summary', el).filter((x) => x.offsetParent !== null);
      if (!f.length) return; const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', key, true);
    bg.addEventListener('mousedown', (e) => { if (e.target === bg) close(); });
    $('[data-dlg-x]', el).addEventListener('click', close);
    const first = $('input,select,textarea,button:not([data-dlg-x])', el); if (first) first.focus();
    return { el, body: $('.dlg-body', el), close };
  }
  return { ago, say, undo, dialog };
})();
