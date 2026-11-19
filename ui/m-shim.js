'use strict';
/* 2T5 DIT+ phone page /m (companion phase 1, READ-ONLY): the few helpers that app.js gives the desktop page ($, $$, esc, S, fb, api, toast, poll, show), so alerts.js,
   kit.js and live-render.js run unchanged on the phone page without loading the desktop app. Same names, same shapes (the pattern of solo-shim.js). Loaded first, in <head>.
   api() refuses every POST: phase 1 has no controls, and a button that slipped in could not act. poll() reads /api/state (ETag, 304 = nothing to do) and hands the alerts
   to alerts.js through S.st; S.st.cards is empty on purpose, so "Show" on an alert opens the Live tab instead of hunting for a desktop card. */
/* the boot screen is for a true first load only: shown when this session never booted AND no last-known state is stored (a resume or a restore paints the stored state at once) */
try { if (!sessionStorage.getItem('dit-m-booted') && !localStorage.getItem('dit-m-last')) document.documentElement.classList.add('first-load'); } catch (e) { document.documentElement.classList.add('first-load'); }
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { view: 'live', st: null, ro: true, okAt: 0, down: false };
const fb = (n) => { n = +n || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return (i ? n.toFixed(n < 10 ? 2 : 1) : n) + ' ' + u[i]; };
const CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
/* the paired-device token of THIS origin (the Tailscale icon and the local-network icon are two apps: each pairs once). A header, never a cookie. */
const MTOK = { get: () => { try { return localStorage.getItem('dit-m-token') || ''; } catch (e) { return ''; } }, set: (t) => { try { t ? localStorage.setItem('dit-m-token', t) : localStorage.removeItem('dit-m-token'); } catch (e) {} } };
const M_POST_OK = /^\/(phone\/(pair|forget)|mac\/\d+\/act)$/;       /* the only POSTs this page may send; the Mac refuses everything else anyway */
async function api(path, body, rid) {
  if (body !== undefined && !M_POST_OK.test(path)) throw new Error('This is not done from the phone. Do it on the Mac.');
  const h = {}, t = MTOK.get();
  if (t) h['X-DIT-Phone'] = t;
  if (rid) h['X-DIT-Request-Id'] = rid;
  if (body !== undefined) h['Content-Type'] = 'application/json';
  const ac = new AbortController(), timer = setTimeout(() => ac.abort(), 15000);          /* no answer in 15 s is said in words, never a spinner for ever */
  let r;
  try { r = await fetch('/api' + path, body === undefined ? { headers: h, signal: ac.signal } : { method: 'POST', headers: h, body: JSON.stringify(body), signal: ac.signal }); }
  catch (e) { clearTimeout(timer); throw new Error(body === undefined ? 'Cannot reach the Mac. Check the Wi-Fi or Tailscale.' : 'No answer from the Mac. It may still have done it: check the list before you try again.'); }
  clearTimeout(timer);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || r.statusText); e.status = r.status; e.code = j.code; throw e; }
  return j;
}
let tt;
function toast(m, ms = 2500) { const t = $('#toast'); if (!t) return; t.textContent = m; t.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => t.classList.remove('on'), ms); }
function undoMsg() {}
/* the last /api/state, as the server sent it (S.st has the same data minus the desktop cards) */
const M_STATE = { raw: null, tag: '' };
async function poll() {
  try {
    const r = await fetch('/api/state', M_STATE.tag && S.st ? { headers: { 'If-None-Match': M_STATE.tag } } : {});
    if (r.status === 304 && S.st) { S.okAt = Date.now(); S.down = false; document.dispatchEvent(new CustomEvent('m-state')); return; }
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || r.statusText);
    M_STATE.tag = r.headers.get('ETag') || ''; M_STATE.raw = j;
    S.st = Object.assign({}, j, { cards: [] }); S.okAt = Date.now(); S.down = false;
    document.dispatchEvent(new CustomEvent('m-state'));
  } catch (e) { S.down = true; document.dispatchEvent(new CustomEvent('m-state')); }
}
/* alerts.js asks for a desktop view by name; the phone has four places */
function show(v) { const map = { offload: 'live', live: 'live', reports: 'reports', library: 'clips' }; if (window.MApp) window.MApp.select(map[v] || 'more'); return Promise.resolve(); }
