'use strict';
/* 2T5 DIT+ Player window: the few helpers that app.js gives the main DIT+ page ($, $$, esc, S, api, toast, undoMsg, fb), so player.js, kit.js and proxies.js run unchanged in a window that
   does NOT load the main app (no project, card or offload code). Same names, same shapes. Loaded first.
   api() also maps the calls those modules make for the main app onto the Player's own routes (docs/standalone-player.md of feature/finder-open): LUT list, export presets, the queue (= the
   standalone export jobs), Power saver. The modules stay untouched; this is the one place that knows both vocabularies. */
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { view: 'player', st: { settings: {}, project: { id: 0 } }, ro: false };
const fb = (n) => { n = +n || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return (i ? n.toFixed(n < 10 ? 1 : 0) : n) + ' ' + u[i]; };
const eta = (s) => (s == null ? '' : s < 90 ? s + ' s' : Math.round(s / 60) + ' min');
const SOLO = { cur: null, ps: { on: false, auto: true, floor_pct: 30 } };            /* cur: the standalone id of the clip in the player */
async function raw(path, body) {
  const r = await fetch('/api' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 403) S.ro = true; throw new Error(j.error || r.statusText); }
  return j;
}
/* a standalone export job -> the shape of a DIT+ queue job, so the queue component (stop, progress, per-clip rows) renders it unchanged */
function expJob(x, i) {
  const st = x.state === 'waiting' ? 'queued' : x.state === 'interrupted' ? 'stopped' : x.state,   /* interrupted (app closed mid-export) shows as Stopped with Resume */ pct = x.pct > 1 ? x.pct / 100 : (x.pct || 0), done = x.state === 'done', bad = x.state === 'failed';
  return { id: x.id, name: x.name || 'Export', kind: 'export', state: st, pos: i, preset: { name: 'Export', codec: '' }, dest: { mode: 'folder', path: x.out || '' }, clips_total: 1, clips_done: done ? 1 : 0, clips_ok: done ? 1 : 0, clips_failed: bad ? 1 : 0,
    bytes_out: x.bytes || 0, elapsed: x.started ? Math.max(0, Math.round((x.finished || Date.now() / 1000) - x.started)) : 0, eta_s: x.eta_s, frames_done: 0, frames_total: 0, pct: done ? 1 : pct, free_bytes: null, waiting: x.waiting || null, energy: null,
    current: st === 'running' ? { rel: x.name, frames_done: 0, frames_total: 0 } : null, clips: [{ clip_id: x.clip_id, rel: x.name, state: done ? 'done' : bad ? 'failed' : st === 'running' ? 'running' : 'queued', reason: x.reason, verify: x.verify || null }] };
}
async function api(path, body) {
  const POST = body !== undefined; let m;
  if (SOLO.cur && path === '/luts') return raw(`/standalone/${SOLO.cur}/luts`, body);
  if (path === '/proxy-presets') {
    if (!POST) { const j = await raw('/standalone/presets'); return { presets: (j.builtin || []).concat(j.custom || []), last_used: j.last_used, default: j.default }; }
    const nm = body.name, p = Object.assign({}, body); delete p.name; return raw('/standalone/presets', { name: nm, preset: p });
  }
  if (!POST && /^\/queue(\?|$)/.test(path)) { const j = await raw('/standalone/exports'); return { jobs: (j.jobs || []).map(expJob), hold: !!j.paused, paused: !!j.paused, parallel: 1, offload_running: false, worker: true, power: j.power || {} }; }
  if (POST && (m = /^\/queue\/([^/]+)\/([\w-]+)$/.exec(path))) {
    if (m[1] === 'all') return { ok: true };
    const act = { stop: 'stop', pause: 'stop', resume: 'retry', retry: 'retry', 'start-now': 'start-now', cancel: 'remove' }[m[2]]; if (!act) return { ok: true };
    return raw(`/standalone/exports/${encodeURIComponent(m[1])}/${act}`, {});
  }
  if (path === '/power') {
    if (!POST) {
      const [j, e] = await Promise.all([raw('/standalone/settings'), raw('/standalone/exports')]); const ps = j.power_saver || {}; SOLO.ps = Object.assign(SOLO.ps, ps);
      const pw = e.power || {};     /* the real battery, Low Power Mode and why Power saver is on, from the server */
      return Object.assign({ battery: { has_battery: false }, low_power_mode: false, power_saver_active: !!ps.on }, pw, { power_saver: Object.assign({}, pw.power_saver || {}, ps) });
    }
    SOLO.ps = Object.assign(SOLO.ps, body.power_saver || {}); return raw('/standalone/settings', { power_saver: SOLO.ps });
  }
  if (POST && path === '/settings') return raw('/standalone/settings', body);
  return raw(path, body);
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
