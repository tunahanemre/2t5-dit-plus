'use strict';
/* 2T5 DIT+ Player window: the few helpers that app.js gives the main DIT+ page ($, $$, esc, S, api, toast, undoMsg, fb), so player.js, kit.js and proxies.js run unchanged
   in a window that does NOT load the main app (no project, card or offload code). Same names, same shapes. Loaded first. */
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { view: 'player', st: { settings: {}, project: { id: 0 } }, ro: false };
const fb = (n) => { n = +n || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + ' ' + u[i]; };
const eta = (s) => (s == null ? '' : s < 90 ? s + ' s' : Math.round(s / 60) + ' min');
async function api(path, body) {
  const r = await fetch('/api' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 403) S.ro = true; throw new Error(j.error || r.statusText); }
  return j;
}
let tt;
function toast(m, ms = 2500) { const t = $('#toast'); if (!t) return; t.textContent = m; t.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => t.classList.remove('on'), ms); }
function undoMsg(text, fn, done) {
  const u = $('#undo'); if (!u) return; u.hidden = false; u.innerHTML = `<span>${esc(text)}</span><button type="button" id="undo-go">Undo</button><button type="button" id="undo-x" aria-label="Dismiss">&times;</button>`;
  $('#undo-x').onclick = () => { u.hidden = true; }; $('#undo-go').onclick = async () => { u.hidden = true; try { await fn(); toast(done || 'Undone'); } catch (e) { toast('Could not undo: ' + e.message, 5000); } };
  setTimeout(() => { u.hidden = true; }, 10000);
}
/* the clip helpers player.js and proxies.js ask the Clips page for; a Player clip has no project fields, so they answer empty */
const DITSlate = { val: () => '', key: (c) => c && (c.clip_id || c.base), find: () => null, cname: (c) => (c && c.name) || '', edit: async () => {}, reload: () => {}, L: { clips: [], sel: new Set(), dk: null } };
