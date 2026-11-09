'use strict';
/* 2T5 SYNC+ window: the few helpers app.js gives the main DIT+ page ($, $$, esc, S, api, toast, undoMsg, fb), so kit.js, fieldrow.js and player.js run unchanged in a window that does NOT load the main app.
   Same names, same shapes as ui/solo-shim.js (the Player window). Loaded first.
   api(path, body) talks to the SYNC+ service: every path goes to /api/sp/<path> (the shell's proxy adds the token; the page never sees it). Two paths are special:
     /fs/choose  -> the shell's native export-folder chooser (Shell.PickExportFolder), what the Browse... button of ui/fieldrow.js asks;
     /fs/browse  -> not used in the app (the native chooser answers); a plain browser has no shell and cannot choose a folder. */
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { view: 'syncplus', st: { settings: {}, project: { id: 0 } }, ro: false };
const fb = (n) => { n = +n || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + ' ' + u[i]; };
const SPSHELL = () => (window.go && window.go.main && window.go.main.Shell) || window.__spShell || null;      /* the Go shell's bound object (window.__spShell = the test double) */
async function raw(path, body) {
  const r = await fetch('/api' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || r.statusText); e.status = r.status; e.body = j; throw e; }
  return j;
}
async function api(path, body) {
  if (path === '/fs/choose') {
    const sh = SPSHELL(); if (!sh || !sh.PickExportFolder) throw new Error('This page has no folder chooser here.');
    const p = await sh.PickExportFolder((body && body.start) || ''); return p ? { path: p } : { cancelled: true };
  }
  return raw('/sp' + path, body);
}
let tt;
function toast(m, ms = 2500) { const t = $('#toast'); if (!t) return; t.textContent = m; t.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => t.classList.remove('on'), ms); }
function undoMsg(text, fn, done) {
  const u = $('#undo'); if (!u) return; u.hidden = false; u.textContent = '';
  const s = document.createElement('span'); s.textContent = text; u.append(s);
  const go = document.createElement('button'); go.type = 'button'; go.textContent = 'Undo'; go.onclick = async () => { u.hidden = true; try { await fn(); toast(done || 'Undone'); } catch (e) { toast('Could not undo: ' + e.message, 5000); } };
  const x = document.createElement('button'); x.type = 'button'; x.setAttribute('aria-label', 'Dismiss'); x.textContent = '×'; x.onclick = () => { u.hidden = true; };
  u.append(go, x); setTimeout(() => { u.hidden = true; }, 10000);
}
/* player.js asks the Clips page for clip helpers; a SYNC+ window has none */
const DITSlate = { val: () => '', key: (c) => c && (c.clip_id || c.base), find: () => null, cname: (c) => (c && c.name) || '', edit: async () => {}, reload: () => {}, L: { clips: [], sel: new Set(), dk: null } };
