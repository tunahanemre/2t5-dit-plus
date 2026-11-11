'use strict';
/* Make proxies / dailies (look A): the dialog, the queue panel, the header indicators, the Settings switches, Power saver mode.
   "Same names, same frame rate and timecode as the source": the dialog changes only the picture size, codec, sound, LUT and what is burned in.
   Server (feature/player-api, docs/player-api.md): GET|POST /proxy-presets · POST /proxies {clip_ids | roll, preset, dest, top} · GET /queue · POST /queue/<id>/move|pause|resume|stop|cancel|retry|start-now
   · POST /queue/stop-all|pause-all|resume-all · GET /luts, POST /luts · GET|POST /power. Live progress: the existing SSE stream carries `dailies` (running jobs, current clip); the full job list is read from /queue,
   every 3 s while a job runs, every 30 s otherwise, never while the tab is hidden, three times slower in Power saver mode. Nothing is requested before the live stream has shown it has `dailies` (no 404 on an older server).
   No native dialog; Cancel has Undo (the unfinished clips are queued again), Stop has Resume. Uses $, $$, esc, api, fb, toast, undoMsg, KIT, S, VIEWS, DITSlate. */
const DITPower = (() => {
  const KEY = 'dit-power', st = { charging: true, pct: null, runtime: null, low: false, floor: 30, srv: false, active: false, because: '', srvOn: false, srvAuto: true };
  const get = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch (e) { return {}; } };
  const sv = (k, d) => { const s = typeof S !== 'undefined' && S.st && S.st.settings; if (s && k in s) return s[k]; const v = get()[k]; return v == null ? d : v; };
  const manual = () => (st.srv ? st.srvOn : !!sv('power_saver', false)), auto = () => (st.srv ? st.srvAuto : sv('power_saver_auto', true) !== false);
  const unplugged = () => st.pct != null && !st.charging;
  /* Power saver is on when the switch is on, or by itself when the Mac runs on battery or in macOS Low Power Mode (the server decides when it can: /power) */
  const on = () => (st.srv ? st.active : manual() || (auto() && (unplugged() || st.low)));
  const why = () => (st.srv && st.because ? st.because : manual() ? 'switched on' : unplugged() ? 'on battery' : st.low ? 'Low Power Mode is on' : '');
  async function read() {
    let got = false;
    try {
      if (DITQueue.state.known) {
        const j = await api('/power'), b = j.battery || {}, ps = j.power_saver || {};
        st.srv = true; st.pct = b.has_battery === false || b.pct == null ? null : +b.pct; st.charging = b.ac != null ? !!b.ac || !!b.charging : b.charging !== false; st.runtime = b.minutes_remaining == null ? null : Math.round(+b.minutes_remaining);
        st.low = !!j.low_power_mode; st.floor = ps.floor_pct == null ? 30 : +ps.floor_pct; st.active = !!j.power_saver_active; st.because = j.active_because || ''; st.srvOn = !!ps.on; st.srvAuto = ps.auto !== false; got = true;
      }
    } catch (e) { /* older server: the browser's own battery below */ }
    if (!got && typeof navigator !== 'undefined' && navigator.getBattery) { try { const x = await navigator.getBattery(); st.pct = Math.round(x.level * 100); st.charging = x.charging; st.runtime = x.dischargingTime && isFinite(x.dischargingTime) ? Math.round(x.dischargingTime / 60) : null; } catch (e) {} }
    paint();
  }
  /* one place that changes a power setting: the server when it has /power, else this browser */
  async function setPower(o) {
    if (st.srv) { try { await api('/power', { power_saver: o }); } catch (e) { toast(e.message, 4000); } await read(); return; }
    Object.entries(o).forEach(([k, v]) => setSetting(k === 'on' ? 'power_saver' : k === 'auto' ? 'power_saver_auto' : 'battery_floor', v)); if (o.floor_pct != null) st.floor = o.floor_pct; paint();
  }
  const rt = (m) => (m == null ? '' : m >= 60 ? Math.floor(m / 60) + ' h ' + String(m % 60).padStart(2, '0') + ' min' : m + ' min');
  function paint() {
    const top = document.querySelector('.top'); if (!top) return; let w = document.getElementById('px-batt');
    if (st.pct == null && !on()) { if (w) w.hidden = true; document.documentElement.classList.toggle('powersaver', false); return; }
    if (!w) { w = document.createElement('span'); w.id = 'px-batt'; w.className = 'px-batt'; top.insertBefore(w, document.getElementById('stat')); }
    w.hidden = false; const low = st.pct != null && !st.charging && st.pct < st.floor, ps = on();
    w.className = 'px-batt' + (low ? ' low' : '');
    w.innerHTML = `${st.pct == null ? '' : `<span class="pb" title="Battery${st.charging ? ', charging' : ''}${st.runtime ? ', about ' + rt(st.runtime) + ' left' : ''}"><i class="bt${st.charging ? ' ch' : ''}"><b style="width:${Math.max(4, st.pct)}%"></b></i><span class="mono">${st.pct}%${st.charging ? ' +' : ''}</span>${!st.charging && st.runtime ? `<span class="small muted pb-rt"> ${esc(rt(st.runtime))}</span>` : ''}</span>`}<button type="button" class="ibtn px-leaf" id="px-leaf" aria-pressed="${ps}" aria-label="Power saver mode" title="Power saver mode: ${ps ? 'on (' + why() + ')' : 'off'}. Click to switch."><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 19C5 9 11 4 20 4c0 9-5 15-15 15zM5 19l8-8"/></svg></button>`;
    document.documentElement.classList.toggle('powersaver', ps);
  }
  document.addEventListener('click', async (e) => { if (e.target.closest && e.target.closest('#px-leaf')) { const v = !manual(); await setPower({ on: v }); toast(v ? 'Power saver mode on' : (on() ? 'Power saver mode is off, but it is on by itself now (' + why() + ')' : 'Power saver mode off'), 2800); } });
  setInterval(() => { if (!document.hidden) read(); }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) read(); });
  setTimeout(read, 800);
  return { on, why, state: st, manual, auto, read, paint, rt, sv, setPower };
})();

/* a setting the server may not list yet: sent to the server when it does, kept in this browser until then */
function setSetting(k, v) {
  const lst = S.st && S.st.settings && k in S.st.settings;
  if (lst) { api('/settings', { [k]: v }).then(() => { S.st.settings[k] = v; }).catch((e) => toast(e.message, 4000)); } else { try { const o = JSON.parse(localStorage.getItem('dit-power') || '{}'); o[k] = v; localStorage.setItem('dit-power', JSON.stringify(o)); } catch (e) {} }
  if (S.st && S.st.settings) S.st.settings[k] = v; DITPower.paint();
  return lst;
}

const DITQueue = (() => {
  const Q = { known: false, jobs: [], pausedAll: false, offload: false, at: 0, open: new Set(), timer: null, busy: false, lastLive: 0 };
  const fbytes = (n) => (n == null ? '' : fb(n));
  const clock = (s) => { if (s == null) return ''; s = Math.round(s); return s >= 3600 ? Math.floor(s / 3600) + ':' + String(Math.floor(s % 3600 / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0') : Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
  const STATE = { running: 'Running', queued: 'Queued', paused: 'Paused', stopped: 'Stopped', done: 'Done', failed: 'Needs attention', partial: 'Done, some failed', cancelled: 'Canceled', waiting_battery: 'Waiting for battery', paused_offload: 'Paused while a card offloads' };
  const WHY = { no_space: 'The drive is full.', decoder_missing: 'The decoder for this camera format is not installed on this Mac.', source_missing: 'The source file is not on a drive that is plugged in.', verify_failed: 'The new file does not match the source, so it was not kept.', cancelled: 'Canceled.' };
  const reason = (c) => esc(c.error_text || WHY[c.error] || c.error || 'It did not finish.');
  const pct = (f) => Math.round(Math.max(0, Math.min(1, +f || 0)) * 100);
  const bar = (f, cls, label) => `<span class="bar ${cls || ''}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct(f)}" aria-label="${esc(label || 'Progress')}"><i style="width:${pct(f)}%"></i></span>`;
  const vchip = (ok, t) => `<span class="chip ${ok === true ? 'ok' : ok === false ? 'bad' : ''}">${ok === true ? '&#10003; ' : ok === false ? '&times; ' : ''}${t}</span>`;
  const base = (p) => String(p || '').split('/').pop();

  /* the server's job -> what the panel draws (a job that is already in this shape passes through) */
  function norm(j) {
    if (j.clips_total == null && j.total != null) return j;
    const cur = j.current, sus = cur && cur.suspended, W = j.waiting;
    let state = j.state; if (state === 'queued' && W) state = /copying|offload/i.test(W) ? 'paused_offload' : 'waiting_battery'; else if (state === 'running' && sus) state = 'paused_offload';
    const ok = (x) => x === true || x === 'done' || x === 'ok' || x === 'verified';
    return { id: j.id, name: j.name, preset: j.preset && j.preset.name, state, wait: W, total: j.clips_total, done: j.clips_done, failed: j.clips_failed, frac: j.pct, fps: cur && cur.encode_fps, speed: cur && cur.speed, eta_s: j.eta_s, elapsed_s: j.elapsed, bytes: j.bytes_out, dest_free: j.free_bytes,
      energy: j.energy, raw: j, current: cur && { name: base(cur.rel), frac: cur.pct },
      clips: (j.clips || []).map((c) => ({ clip_id: c.clip_id, name: base(c.rel), rel: c.rel, state: ok(c.state) ? 'done' : c.state, frac: c.pct != null ? c.pct : ok(c.state) ? 1 : 0, error_text: c.reason,
        verify: c.verify && c.verify.checks ? Object.fromEntries(Object.entries(c.verify.checks).map(([k, v]) => [k, v && typeof v === 'object' ? !!v.ok : !!v])) : null })) };
  }
  function clipRow(c) {
    const v = c.verify, names = { name: 'name', fps: 'fps', tc: 'TC', reel: 'reel', frames: 'frames', audio: 'sound' }, vs = v ? Object.keys(names).filter((k) => k in v).map((k) => vchip(v[k], names[k])).join('') : '';
    const st = c.state === 'failed' ? `<span class="chip bad">failed</span>` : c.state === 'done' ? `<span class="chip ok">verified</span>` : c.state === 'running' ? '<span class="chip">encoding</span>' : `<span class="chip">${esc(c.state || 'waiting')}</span>`;
    return `<div class="qc ${c.state === 'failed' ? 'bad' : ''}"><b class="mono">${esc(c.name || c.rel)}</b>${st}${c.state === 'running' || c.frac != null && c.state !== 'done' && c.state !== 'failed' && c.frac > 0 ? bar(c.frac) : ''}<span class="qv">${vs}</span>${c.state === 'failed' ? `<span class="qw small">${reason(c)}</span>` : ''}</div>`;
  }
  function jobHtml(j, o) {
    o = o || {}; const st = j.state || 'queued', total = j.total || (j.clips || []).length, done = j.done == null ? (j.clips || []).filter((c) => c.state === 'done').length : j.done, f = j.frac != null ? j.frac : (total ? done / total : 0), cur = j.current;
    const failed = (j.clips || []).filter((c) => c.state === 'failed'), isOpen = Q.open.has(j.id) || o.open;
    const chip = `<span class="chip ${st === 'done' ? 'ok' : st === 'failed' || st === 'partial' ? 'bad' : st === 'running' ? 'run' : st === 'waiting_battery' || st === 'paused_offload' ? 'warn' : ''}">${esc(STATE[st] || st)}</span>`;
    const ro = S.ro ? 'disabled' : '', b = (a, t, c) => `<button type="button" class="btn${c ? ' ' + c : ''}" data-qa="${a}" data-id="${j.id}" ${ro}>${t}</button>`;
    const acts = [];
    if (st === 'running') acts.push(b('pause', 'Pause'), b('stop', 'Stop'));
    if (st === 'queued') acts.push(b('top', 'Move to top'), b('pause', 'Pause'));
    if (st === 'paused') acts.push(b('resume', 'Resume'));
    if (st === 'stopped') acts.push(b('resume', 'Resume', 'pri'));
    if (st === 'waiting_battery') acts.push(b('start', 'Start now', 'pri'));
    if (st === 'paused_offload') acts.push(b('start', 'Start now'));
    if (failed.length || st === 'failed' || st === 'partial') acts.push(b('retry', 'Retry failed', 'pri'));
    if (['running', 'queued', 'paused', 'waiting_battery', 'paused_offload'].includes(st)) acts.push(b('cancel', 'Cancel', 'ghost'));
    const head = st === 'stopped' ? `Stopped, ${done} of ${total} done` : st === 'waiting_battery' ? (j.wait || `Waiting: battery below ${j.battery_floor || DITPower.state.floor}%`) : st === 'paused_offload' ? 'Paused while a card offloads. It carries on by itself.' : st === 'done' ? `${done} of ${total} done and verified` : `${done} of ${total} clips`;
    const stats = [['fps', j.fps != null ? (+j.fps).toFixed(1) + ' fr/s' : ''], ['speed', j.speed != null ? (+j.speed).toFixed(1) + 'x real time' : ''], ['ETA', j.eta_s != null ? clock(j.eta_s) : ''], ['elapsed', j.elapsed_s != null ? clock(j.elapsed_s) : ''], ['output', j.bytes != null ? fbytes(j.bytes) : ''], ['drive free', j.dest_free != null ? fbytes(j.dest_free) : '']].filter((x) => x[1]);
    const en = j.energy && j.energy.estimate_pct != null && st !== 'done' ? `<span class="small muted">about ${Math.max(1, Math.round(j.energy.estimate_pct))}% battery</span>` : '';
    return `<article class="qj ${st}${o.dialog ? ' dlg' : ''}" data-qj="${j.id}">
      <div class="qh">${o.dialog ? '' : `<button type="button" class="grip qg" data-qgrip aria-label="Move ${esc(j.name || 'job')}: drag, or Up and Down keys"><i></i><i></i><i></i></button>`}<b class="qn">${esc(j.name || 'Proxy job')}</b>${chip}${j.preset ? `<span class="chip">${esc(j.preset)}</span>` : ''}${window.delChip ? window.delChip(j) : ''}<span class="grow"></span>${acts.join('')}</div>
      ${st === 'done' || st === 'cancelled' ? '' : bar(f, st === 'failed' || st === 'partial' ? 'warn' : st === 'running' ? '' : 'idle')}
      <div class="qs small"><b>${esc(head)}</b>${st === 'running' ? ` · ${pct(f)}%` : ''} ${en}</div>
      ${cur && st === 'running' ? `<div class="qcur"><span class="mono small">${esc(cur.name || '')}</span>${bar(cur.frac)}</div>` : ''}
      ${stats.length ? `<div class="qst">${stats.map(([k, v]) => `<span><small>${k}</small><b class="mono">${esc(v)}</b></span>`).join('')}</div>` : ''}
      ${failed.length ? `<div class="note bad qfail">${failed.slice(0, 3).map((c) => `<div><b>${esc(c.name || c.rel)}</b> ${reason(c)}</div>`).join('')}${failed.length > 3 ? `<div class="small">and ${failed.length - 3} more</div>` : ''}</div>` : ''}
      ${(j.clips || []).length ? `<details class="sec2" data-qdet="${j.id}" ${isOpen ? 'open' : ''}><summary>Each clip (${(j.clips || []).length})</summary><div class="qcl">${(j.clips || []).map(clipRow).join('')}</div></details>` : ''}</article>`;
  }
  function panelHtml() {
    const J = Q.jobs, run = J.filter((j) => j.state === 'running').length, any = J.some((j) => ['running', 'queued', 'waiting_battery'].includes(j.state)), ro = S.ro ? 'disabled' : '';
    const hold = Q.pausedAll ? '<div class="note qhold"><b>The queue is on hold.</b> Nothing starts until you press Resume all.</div>' : Q.offload && J.some((j) => j.state === 'queued' || j.state === 'paused_offload') ? '<div class="note qhold info"><b>Paused while a card offloads.</b> The offload has priority; the queue carries on by itself afterwards.</div>' : '';
    /* the settings live above (DITProxies.page); this is only the jobs list, with the queue-wide buttons */
    return `<h2 class="sec">Jobs</h2><div class="panel qpanel">${J.length ? `<div class="row" style="margin-top:0"><span class="grow"></span>${Q.pausedAll ? `<button type="button" class="btn pri" data-qall="resume" ${ro}>Resume all</button>` : `<button type="button" class="btn" data-qall="pause" ${ro} ${any ? '' : 'disabled'}>Pause all</button>`}<button type="button" class="btn" data-qall="stop" ${ro} ${run || any ? '' : 'disabled'}>Stop all</button></div>` : ''}
      ${hold}<div id="q-list">${J.length ? J.map((j) => jobHtml(j)).join('') : '<div class="muted small">No proxy jobs yet. Choose the settings above and press Start now or Add to queue.</div>'}</div></div>`;
  }
  /* repaint only when something changed; open details and focus stay */
  function paint() {
    const host = document.getElementById('queue-host'); const sig = JSON.stringify([Q.jobs.map((j) => Object.assign({}, j, { raw: 0 })), Q.pausedAll, Q.offload, S.ro]);
    if (host && host.dataset.sig !== sig && !document.body.classList.contains('sorting') && !Q.drag) { host.dataset.sig = sig; const d = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.qgrip !== undefined ? document.activeElement.closest('[data-qj]') : null; host.innerHTML = panelHtml(); if (d) { const g = host.querySelector(`[data-qj="${d.dataset.qj}"] [data-qgrip]`); if (g) g.focus({ preventScroll: true }); } }
    document.querySelectorAll('[data-qdlg]').forEach((e) => { const j = Q.jobs.find((x) => String(x.id) === e.dataset.qdlg); if (j) { const h = jobHtml(j, { dialog: true, open: true }); if (e.dataset.sig !== h) { e.dataset.sig = h; e.innerHTML = h; } } });
    header();
  }
  function header() {
    const top = document.querySelector('.top'); if (!top) return; let w = document.getElementById('px-job'); const run = Q.jobs.filter((j) => j.state === 'running'), act = Q.jobs.filter((j) => ['running', 'queued', 'waiting_battery', 'paused_offload'].includes(j.state));
    if (!act.length && !Q.pausedAll) { if (w) w.hidden = true; return; }
    if (!w) { w = document.createElement('span'); w.id = 'px-job'; w.className = 'px-job'; top.insertBefore(w, document.getElementById('px-batt') || document.getElementById('stat')); }
    w.hidden = false; const tot = act.reduce((n, j) => n + (j.total || 0), 0), dn = act.reduce((n, j) => n + (j.done || 0), 0), f = tot ? dn / tot : 0, cur = run[0] && run[0].frac != null ? run[0].frac : f;
    w.innerHTML = `<button type="button" class="chip px-jb" id="px-jb" title="Proxy jobs. Opens Dailies.">${Q.pausedAll ? 'Queue on hold' : run.length ? `Proxies ${dn}/${tot} · ${pct(cur)}%` : 'Proxies queued'}<span class="bar mini" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct(f)}" aria-label="All proxy jobs progress"><i style="width:${pct(f)}%"></i></span></button><button type="button" class="btn ghost px-sa" data-qall="${Q.pausedAll ? 'resume' : 'stop'}" ${S.ro ? 'disabled' : ''}>${Q.pausedAll ? 'Resume all' : 'Stop all'}</button>`;
  }
  const delay = () => { const run = Q.jobs.some((j) => j.state === 'running'); return (run ? 3000 : 30000) * (DITPower.on() ? 3 : 1); };
  async function load(force) {
    if (!Q.known) return;      /* the live stream has not shown `dailies` yet: no request, so no 404 on an older server */
    if (!force && (document.hidden || Q.busy)) return; Q.busy = true;
    try { const j = await api('/queue'); apply(j); } catch (e) { /* the route is not there: the panel stays idle */ }
    Q.busy = false;
  }
  function apply(j) { Q.jobs = (j.jobs || j.queue || []).map(norm); Q.pausedAll = !!(j.hold || j.paused_all || j.paused); Q.offload = !!(j.offload_running || j.offload_active); Q.at = Date.now(); paint(); const d = delay(); if (d !== Q.d) { Q.d = d; loop(); } }
  /* the live stream (5 Hz): `dailies` = the running jobs with their current clip. Merge the numbers at once; a new job or a changed state asks /queue for the whole list. */
  function live(arr) {
    if (!Array.isArray(arr)) return; if (!Q.known) { Q.known = true; load(true); DITPower.read(); return; }
    let changed = false, ask = false;
    arr.forEach((l) => {
      const j = Q.jobs.find((x) => x.id === l.id); if (!j) { ask = true; return; }
      if (l.state && l.state !== (j.raw && j.raw.state) && !(j.state === 'paused_offload' && l.suspended)) ask = true;
      const cur = { name: base(l.clip), frac: l.frames_total ? l.frames_done / l.frames_total : l.pct };
      if (JSON.stringify([j.fps, j.speed, j.current]) !== JSON.stringify([l.fps, l.speed, cur])) { j.fps = l.fps; j.speed = l.speed; j.current = l.clip ? cur : null; changed = true; }
    });
    if (Q.jobs.some((j) => j.state === 'running') && !arr.length) ask = true;
    if (ask && Date.now() - Q.lastLive > 1500) { Q.lastLive = Date.now(); load(true); } else if (changed) paint();
  }
  function loop() { clearTimeout(Q.timer); Q.timer = setTimeout(async () => { await load(); loop(); }, delay()); }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { load(true); loop(); } else clearTimeout(Q.timer); });

  async function post(path, body) { try { const r = await api(path, body || {}); await load(true); return r; } catch (e) { toast(e.message, 5000); } }
  async function doAction(a, id) {
    const j = Q.jobs.find((x) => String(x.id) === String(id)), nm = (j && j.name) || 'job';
    if (a === 'top') { await post(`/queue/${id}/move`, { to: 'top' }); toast('Moved to the top', 1800); return; }
    if (a === 'pause') { await post(`/queue/${id}/pause`); toast('Paused ' + nm, 1800); return; }
    if (a === 'resume') { await post(`/queue/${id}/resume`); toast('Resumed ' + nm, 1800); return; }
    if (a === 'start') { await post(`/queue/${id}/start-now`); toast('Started now', 1800); return; }
    if (a === 'retry') { await post(`/queue/${id}/retry`); toast('Retrying the clips that failed', 2200); return; }
    if (a === 'stop') { const r = await post(`/queue/${id}/stop`); if (r) toast(`Stopped ${nm}. The finished clips are kept. Press Resume to carry on.`, 4500); return; }
    if (a === 'cancel') {
      const left = j ? (j.clips || []).filter((c) => c.state !== 'done' && c.clip_id).map((c) => c.clip_id) : [], pre = j && j.raw && j.raw.preset;
      const r = await post(`/queue/${id}/cancel`);
      if (r) undoMsg(`Canceled ${nm}. The finished clips are kept.`, async () => { if (!left.length || !pre) throw new Error('nothing left to queue again'); await api('/proxies', { clip_ids: left, preset: pre, dest: (j.raw && j.raw.dest && j.raw.dest.mode) ? { mode: j.raw.dest.mode, path: j.raw.dest.path } : { mode: 'default' }, name: nm }); await load(true); }, 'Queued again: the unfinished clips');
    }
  }
  document.addEventListener('click', async (e) => {
    const t = e.target; if (!t.closest) return;
    const qa = t.closest('[data-qa]'); if (qa) { e.preventDefault(); return doAction(qa.dataset.qa, qa.dataset.id); }
    const all = t.closest('[data-qall]'); if (all) { const a = all.dataset.qall; await post(`/queue/${a}-all`); toast({ pause: 'Queue paused', resume: 'Queue resumed', stop: 'Everything stopped. The finished clips are kept. Press Resume all to carry on.' }[a], 3500); return; }
    if (t.closest('#px-jb')) { if (S.view !== 'dailies') await show('dailies'); return; }
  });
  document.addEventListener('toggle', (e) => { const d = e.target; if (d.matches && d.matches('details[data-qdet]')) { d.open ? Q.open.add(+d.dataset.qdet) : Q.open.delete(+d.dataset.qdet); } }, true);
  /* drag a job by its grip (or Up / Down on the grip): the new place is sent to the server */
  document.addEventListener('pointerdown', (e) => {
    const g = e.target.closest && e.target.closest('[data-qgrip]'); if (!g || e.button > 0) return; const card = g.closest('[data-qj]'), list = card.parentElement; const y0 = e.clientY; let on = false;
    const mv = (ev) => { if (!on) { if (Math.abs(ev.clientY - y0) < 4) return; on = true; Q.drag = true; card.classList.add('is-lifted'); } card.style.transform = `translateY(${ev.clientY - y0}px)`; };
    const up = async (ev) => {
      document.removeEventListener('pointermove', mv, true); document.removeEventListener('pointerup', up, true); card.classList.remove('is-lifted'); card.style.transform = ''; Q.drag = false; if (!on) return;
      const cards = [...list.children].filter((c) => c.dataset.qj && c !== card); let to = cards.length; cards.forEach((c, i) => { const r = c.getBoundingClientRect(); if (ev.clientY < r.top + r.height / 2 && to === cards.length) to = i; });
      await post(`/queue/${card.dataset.qj}/move`, { to }); const host = document.getElementById('queue-host'); if (host) host.dataset.sig = '';
    };
    document.addEventListener('pointermove', mv, true); document.addEventListener('pointerup', up, true);
  });
  document.addEventListener('keydown', async (e) => { const g = e.target.closest && e.target.closest('[data-qgrip]'); if (!g || !['ArrowUp', 'ArrowDown'].includes(e.key)) return; e.preventDefault(); const card = g.closest('[data-qj]'), i = Q.jobs.findIndex((j) => String(j.id) === card.dataset.qj), to = i + (e.key === 'ArrowUp' ? -1 : 1); if (to < 0 || to >= Q.jobs.length) return; await post(`/queue/${card.dataset.qj}/move`, { to }); toast('Moved to place ' + (to + 1), 1500); });

  function mount() { const m = $('#main'); if (!m || document.getElementById('queue-host')) return; const h = document.createElement('div'); h.id = 'queue-host'; m.appendChild(h); h.innerHTML = panelHtml(); h.dataset.sig = ''; load(true); }
  /* The Dailies tab: the settings and the Before | After preview (DITProxies.page), then the jobs. No popup. */
  if (typeof VIEWS !== 'undefined') VIEWS.dailies = async () => { const m = $('#main'); m.innerHTML = '<h2 class="sec">Proxies and dailies</h2><div id="px-page" class="pxp"></div>'; await DITProxies.page($('#px-page')); mount(); };
  loop();
  return { live, jobs: () => Q.jobs, jobHtml, state: Q, load, apply, norm };
})();

/* ---------------------------------------------------------------------------------------------------------------- the dialog */
const DITProxies = (() => {
  /* built-in presets as the server defines them (dit/dailies.py BUILTIN); the server's own list replaces these when it answers */
  const BUILTIN = [
    { id: 'edit', name: 'Edit proxies', codec: 'prores_proxy', res: { mode: 'half' }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] }, avid: false },
    { id: 'avid', name: 'Avid proxies', codec: 'dnxhr_lb', res: { mode: 'half' }, audio: 'camera', lut: { on: false }, tc_track: { mode: 'source' }, tc_burn: { mode: 'off' }, watermark: { on: false, items: [] }, avid: true, ale: true },
    { id: 'dailies', name: 'Review dailies', codec: 'h264', res: { mode: 'width', value: 1920 }, audio: 'synced', lut: { on: true, source: 'auto' }, tc_track: { mode: 'source' }, tc_burn: { mode: 'source', x_pct: 2, y_pct: 91, anchor: 'tl', scale_pct: 4, text_opacity: 80, bg: 'box', bg_opacity: 60 }, watermark: { on: true, items: [{ field: 'clip_name', x_pct: 2, y_pct: 4, anchor: 'tl', scale_pct: 3.4, text_opacity: 80, bg: 'box', bg_opacity: 60 }] }, avid: false },
  ];
  const HINT = { edit: 'ProRes Proxy at half size, camera sound, no LUT, no burn-in. Relinks in your editor.', avid: 'DNxHR LB at half size in MXF with an ALE per roll, no LUT, no burn-in. Relinks in Avid.', dailies: 'H.264, 1920 wide, recorder sound (camera sound where none is synced), LUT on, timecode and clip name burned in.' };
  const CODECS = [['h264', 'H.264 (small, plays anywhere)'], ['h265', 'H.265'], ['prores_proxy', 'ProRes Proxy'], ['prores_lt', 'ProRes LT'], ['prores_422', 'ProRes 422'], ['prores_hq', 'ProRes HQ'], ['dnxhr_lb', 'DNxHR LB'], ['dnxhr_sq', 'DNxHR SQ'], ['dnxhr_hq', 'DNxHR HQ']];
  const RES = [['full', 'Same as the source'], ['half', 'Half size'], ['quarter', 'Quarter size'], ['w3840', '3840 wide'], ['w1920', '1920 wide'], ['w1280', '1280 wide'], ['w960', '960 wide']];
  const AUDIO = [['camera', 'Camera'], ['synced', 'Recorder'], ['both', 'Both'], ['none', 'None']];
  const ls = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const ITEMS0 = () => [
    { id: 'tc', field: null, label: 'Timecode', on: true, x: 2, y: 91, size: 4.2, op: 100, color: '#FFFFFF', bg: 'box', bgc: '#000000', bgop: 60, pad: .6, outline: false },
    { id: 'name', field: 'clip_name', label: 'Clip name', on: true, x: 2, y: 4, size: 3.4, op: 100, color: '#FFFFFF', bg: 'box', bgc: '#000000', bgop: 60, pad: .6, outline: false },
    { id: 'scene', field: 'scene_take', label: 'Scene / take', on: false, x: 70, y: 4, size: 3.4, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: .6, outline: true },
    { id: 'camera', field: 'camera', label: 'Camera', on: false, x: 70, y: 91, size: 3.4, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: .6, outline: true },
    { id: 'date', field: 'date', label: 'Date', on: false, x: 40, y: 4, size: 3.4, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: .6, outline: true },
    { id: 'custom', field: 'custom_text', label: 'Custom text', on: false, x: 40, y: 47, size: 5, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: .6, outline: true, text: 'FOR REVIEW' },
  ];
  const SPOTS = [['tl', 'Top left', 2, 4], ['tc', 'Top center', 38, 4], ['tr', 'Top right', 74, 4], ['bl', 'Bottom left', 2, 91], ['bc', 'Bottom center', 38, 91], ['br', 'Bottom right', 74, 91]];
  /* the server stores an item by an ANCHOR point (e.g. bottom centre at 50 / 97); the preview moves items by their top-left corner. Converting an anchored preset uses a nominal text size. */
  const toTL = (x, y, anchor, size) => { const a = anchor || 'tl'; const dx = a[1] === 'c' ? 12 : a[1] === 'r' ? 24 : 0, dy = a === 'c' ? size * .7 : a[0] === 'b' ? size * 1.5 : a[0] === 'c' ? size * .7 : 0; return [clamp(x - dx, 0, 100), clamp(y - dy, 0, 100)]; };
  const resOf = (r) => (!r ? 'w1920' : r.mode === 'width' ? 'w' + (r.value || r.width || 1920) : r.mode === 'half' ? 'half' : r.mode === 'quarter' ? 'quarter' : 'full');
  const resTo = (v) => (v.startsWith('w') ? { mode: 'width', value: +v.slice(1), width: +v.slice(1) } : { mode: v });
  const itemFrom = (d, src) => { const it = Object.assign({}, d); if (!src) return it; const [x, y] = toTL(src.x_pct == null ? d.x : src.x_pct, src.y_pct == null ? d.y : src.y_pct, src.anchor, src.scale_pct || d.size); Object.assign(it, { on: true, x, y, size: src.scale_pct || d.size, op: src.text_opacity == null ? 100 : src.text_opacity, color: src.text_color || d.color, bg: src.bg || 'none', bgc: src.bg_color || d.bgc, bgop: src.bg_opacity == null ? d.bgop : src.bg_opacity, pad: src.padding_pct == null ? d.pad : src.padding_pct, outline: !!(src.outline || src.shadow) }); if (src.text) it.text = src.text; return it; };
  /* a server preset -> the form model (then what the user remembered for it on this browser) */
  function full(p) {
    const o = { id: p.id, name: p.name, hint: p.hint || HINT[p.id] || 'Saved preset', avid: !!p.avid, ale: !!p.ale, res: resOf(p.res), codec: p.codec || 'h264', audio: p.audio || 'camera', lut: { on: !!(p.lut && p.lut.on), mode: (p.lut && p.lut.source) || 'auto', file: (p.lut && p.lut.file_id) || '' },
      tcfile: (p.tc_track && p.tc_track.mode) || 'source', tcstart: (p.tc_track && p.tc_track.start) || '00:00:00:00', burn: (p.tc_burn && p.tc_burn.mode) || 'off', link: false, lockTc: !!(p.avid || p.id === 'edit' || p.id === 'avid'), wm: { on: !!(p.watermark && p.watermark.on) } };
    const items = ITEMS0(), wmi = (p.watermark && p.watermark.items) || []; Object.assign(items[0], itemFrom(items[0], p.tc_burn && p.tc_burn.mode !== 'off' ? p.tc_burn : null)); items[0].on = true;
    items.slice(1).forEach((it, k) => { const src = wmi.find((s) => s.field === it.field); items[k + 1] = src ? itemFrom(it, src) : Object.assign(it, { on: it.id === 'name' && o.wm.on && !wmi.length }); });
    o.items = items;
    const m = ls('dit-px-opt-' + o.id, null); if (m) Object.assign(o, m, { id: o.id, name: o.name, hint: o.hint, avid: o.avid, ale: o.ale, lockTc: o.lockTc, lut: Object.assign(o.lut, m.lut || {}), wm: Object.assign(o.wm, m.wm || {}), items: (m.items && m.items.length ? m.items : items) });
    if (o.lockTc) o.tcfile = 'source'; return o;
  }
  let D = null; const P = { sel: {} };      /* P.sel: the selection carried to the Dailies page (from Clips, a card or the Player) */

  function targets(sel) {
    if (sel.clips && sel.clips.length) return { clips: sel.clips, label: sel.clips.length === 1 ? DITSlate.cname(sel.clips[0]) : sel.clips.length + ' clips selected' };
    if (sel.roll != null) { const cl = ((window.DITSlate && DITSlate.L.clips) || []).filter((c) => c.job_id === +sel.roll && c.kind !== 'sound'); return { roll: +sel.roll, clips: cl, label: sel.label || ('card of job ' + sel.roll) }; }
    const chosen = window.DITSlate ? [...DITSlate.L.sel].map(DITSlate.find).filter((c) => c && c.kind !== 'sound') : [];
    const all = window.DITSlate ? DITSlate.L.clips.filter((c) => c.kind !== 'sound') : [];
    return chosen.length ? { clips: chosen, label: chosen.length + ' clip' + (chosen.length > 1 ? 's' : '') + ' selected' } : { clips: all, label: all.length === 1 ? 'the 1 clip' : 'all ' + all.length + ' clips', all: true };
  }
  const idOf = (c) => c.clip_id || `${c.job_id}~${encodeURIComponent(c.rel)}`;
  const tcOf = (c) => c.tc || '00:00:00:00';
  /* the name burned in: the clip's clean display name. The shared GoPro naming module (fix/report-house-style, DITNaming.displayName) is used when it is loaded; until then the file name without "(3 chapters, +9 sidecars)" */
  const cleanName = (c) => {
    try { if (window.DITNaming && typeof DITNaming.displayName === 'function') { const n = DITNaming.displayName(c); if (n) return String(n); } } catch (e) { /* fall through to the plain name */ }
    return String(c.name || String(c.rel || '').split('/').pop()).replace(/\s*\((?:\d+\s+(?:chapters?|parts?)|\+\d+\s+sidecars?)[^)]*\)\s*$/i, '');
  };
  const itemText = (it, c, o) => {
    const u = (f) => ((c.user || {})[f] || {}).v || '';
    if (it.id === 'tc') return o.burn === 'frames' ? '000000' : o.burn === 'file' ? (o.tcfile === 'zero' ? '00:00:00:00' : o.tcfile === 'custom' ? (o.tcstart || '00:00:00:00') : tcOf(c)) : tcOf(c);
    if (it.id === 'name') return cleanName(c);
    if (it.id === 'scene') return [u('scene') && 'Sc ' + u('scene'), u('take') && 'Tk ' + u('take')].filter(Boolean).join('  ') || 'Sc 12A  Tk 3';
    if (it.id === 'camera') return c.camera || 'Cam A';
    if (it.id === 'date') return new Date().toISOString().slice(0, 10);
    return it.text || '';
  };
  const hex2 = (h, a) => { const m = /^#?([0-9a-f]{6})$/i.exec(h || ''); if (!m) return `rgba(0,0,0,${a})`; const n = parseInt(m[1], 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; };

  function itemStyle(it, fh) {
    const px = Math.max(10, it.size / 100 * fh), bg = it.bg === 'none' ? 'transparent' : hex2(it.bgc, it.bgop / 100), pad = it.pad / 100 * fh;
    const base = `left:${it.x}%;top:${it.y}%;font-size:${px.toFixed(1)}px;color:${hex2(it.color, it.op / 100)};background:${bg};padding:${pad.toFixed(1)}px ${(pad * 1.6).toFixed(1)}px;`;
    return base + (it.bg === 'bar' ? 'left:0;right:0;width:100%;box-sizing:border-box;' : '') + (it.outline ? 'text-shadow:0 0 2px #000,0 0 2px #000,1px 1px 2px #000;' : '');
  }
  function colorBtn(k, id, val, label) { return `<button type="button" class="px-cb px-ctl" data-pxc="${k}" data-pxi="${id}" aria-label="${label} ${esc(val)}" title="${label}: ${esc(val)}"><i style="background:${esc(val)}"></i></button>`; }
  const numF = (it, k, label, step, min, max, v) => `<label class="f px-fld">${label}<input type="number" step="${step}" min="${min}" max="${max}" value="${v}" data-pxit="${it.id}:${k}"></label>`;
  const sldF = (it, k, label, v) => `<label class="f px-fld pl-sl"><span>${label}</span><output>${v}%</output><input type="range" min="0" max="100" value="${v}" data-pxit="${it.id}:${k}" aria-label="${it.label} ${label.toLowerCase()}"></label>`;
  /* one row per burn-in item: its name (a checkbox, except Timecode), then its controls on the same grid as every other setting; an item that is off shows only its name */
  function itemsHtml(o) {
    return o.items.map((it) => {
      const tc = it.id === 'tc', open = tc ? o.burn !== 'off' : it.on;
      const head = tc ? '<b class="px-ih">Timecode</b>' : `<label class="chk px-ih"><input type="checkbox" data-pxit="${it.id}:on" ${it.on ? 'checked' : ''}> <b>${it.label}</b></label>`;
      const first = tc ? `<label class="f px-fld">Burn-in source<select data-pxo="burn">${[['off', 'Off'], ['source', 'Source TC'], ['file', 'File TC'], ['frames', 'Frame count']].map(([v, l]) => `<option value="${v}" ${o.burn === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`
        : it.id === 'custom' && open ? `<label class="f px-fld">Text<input data-pxit="${it.id}:text" value="${esc(it.text || '')}" maxlength="60"></label>` : '';
      const more = open ? numF(it, 'x', 'X %', 0.5, 0, 100, (+it.x).toFixed(1)) + numF(it, 'y', 'Y %', 0.5, 0, 100, (+it.y).toFixed(1)) + numF(it, 'size', 'Size', 0.2, 1, 20, (+it.size).toFixed(1)) + numF(it, 'pad', 'Padding %', 0.1, 0, 10, it.pad)
        + `<label class="f px-fld">Background<select data-pxit="${it.id}:bg"><option value="none" ${it.bg === 'none' ? 'selected' : ''}>None</option><option value="box" ${it.bg === 'box' ? 'selected' : ''}>Box</option><option value="bar" ${it.bg === 'bar' ? 'selected' : ''}>Full-width bar</option></select></label>`
        + `<div class="f px-fld"><span>Text color</span>${colorBtn('color', it.id, it.color, 'Text color')}</div><div class="f px-fld"><span>Background color</span>${colorBtn('bgc', it.id, it.bgc, 'Background color')}</div>`
        + `<div class="f px-fld"><span>Outline</span><label class="chk px-ctl"><input type="checkbox" data-pxit="${it.id}:outline" ${it.outline ? 'checked' : ''}> On</label></div>` + sldF(it, 'op', 'Opacity', it.op) + sldF(it, 'bgop', 'Background opacity', it.bgop) : '';
      return `<div class="px-ir${D.selItem === it.id ? ' cur' : ''}" data-ir="${it.id}">${head}<div class="pxp-g">${first}${more}</div></div>`;
    }).join('');
  }
  function lutChoices(o) {
    const L = D.luts.filter((l) => l.dim !== 1), shows = L.filter((l) => l.show), plain = L.filter((l) => !l.show), cur = o.lut.mode === 'auto' ? 'auto' : o.lut.mode === 'show' ? 'show' : o.lut.mode === 'upload' ? 'upload' : 'file:' + o.lut.file;
    const opt = (v, t) => `<option value="${esc(v)}" ${cur === v ? 'selected' : ''}>${esc(t)}</option>`;
    return opt('auto', "Auto by camera (the viewing LUT for each clip's log)") + (shows.length || D.showId ? opt('show', 'Project show LUT' + (shows[0] ? ': ' + shows[0].name : '')) : '') + plain.map((l) => opt('file:' + l.id, l.name)).join('') + opt('upload', 'Upload .cube');
  }
  /* ---- the Before | After preview: its own persistent box (page: the sticky band at the top; dialog: the top of the body). Empty boxes show a calm placeholder, not alt text. ---- */
  function pvHtml() {
    const ph = '<div class="px-ph" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square"><rect x="3" y="5" width="18" height="14"/><path d="M3 15l5-4 4 3 3-2 6 4"/></svg><span>No frame yet</span></div>';
    return `<div class="px-pvw" id="px-pvw"><div class="px-pvh"><b class="small muted">Preview</b><button type="button" class="btn ghost px-zoom" data-pxzoom>Full size</button></div><div class="px-pv" id="px-pv"><div class="px-fr empty" id="px-after" title="Click for the full size view"><canvas hidden></canvas><img alt="" class="px-raw" hidden>${ph}<div class="px-ov" id="px-ov"></div></div></div><div class="small muted px-pvn" id="px-pvn" aria-live="polite">Looking for the first frame.</div></div>`;
  }
  const SEC = (id, title, body, note) => `<section class="panel pxp-sec" data-pxsec="${id}"><h3 class="pxp-h">${title}</h3>${body}${note ? `<p class="small muted pxp-n">${note}</p>` : ''}</section>`;
  const segHtml = (name, label, list, cur, key, dis) => `<div class="f px-fld wf"><span>${label}</span><span class="seg" role="radiogroup" aria-label="${label}">${list.map(([v, l]) => `<label><input type="radio" name="${name}" value="${v}" data-pxo="${key}" ${cur === v ? 'checked' : ''} ${dis && dis(v) ? 'disabled' : ''}><span>${l}</span></label>`).join('')}</span></div>`;
  /* the settings: labeled sections on ONE grid (label above the field, one height, one baseline per row). Used by the Dailies page and by the Player's export panel. */
  function formHtml(o, T, inDialog) {
    const tile = (p) => `<button type="button" class="pcard px-tile" data-pxp="${esc(p.id)}" aria-pressed="${o.id === p.id}"><b>${esc(p.name)}</b><span class="ex">${esc(p.hint || HINT[p.id] || 'Saved preset')}</span></button>`;
    const lut = o.lut, lk = o.lockTc, ro = S.ro ? 'disabled' : '';
    const tgt = T.hook ? `<div class="px-tgt small muted">For <b>${esc(T.label)}</b></div>`
      : `<section class="panel pxp-tgt"><div class="px-tgt">${T.clips.length ? `<span class="px-tl">Source</span><b>${esc(T.label)}</b>${T.all ? ' <span class="muted">(nothing is selected on the Clips page)</span>' : ''}` : '<span class="px-tl">Source</span><b>No video clips found yet.</b> <span class="muted">Offload a card first, or open Clips and select the clips you want.</span>'}</div>${T.all ? '' : '<button type="button" class="btn ghost px-clr" data-pxclear>Clear</button>'}</section>`;
    const out = SEC('output', T.hook ? 'Format, size and sound' : 'Output', `<div class="pxp-g g2">
        <label class="f px-fld">Resolution<select data-pxo="res">${RES.map(([v, l]) => `<option value="${v}" ${o.res === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="f px-fld">Codec<select data-pxo="codec">${CODECS.map(([v, l]) => `<option value="${v}" ${o.codec === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        ${segHtml('px-au', 'Sound', AUDIO, o.audio, 'audio')}</div>`, T.hook ? '' : "Saved next to the clips on backup drive A, in the proxy folder, by preset and card. Never on the Mac's own disk or the Drive-sync folder.");
    const lutS = SEC('lut', 'LUT', `<div class="px-lutrow"><button type="button" class="btn" data-pxlut aria-pressed="${lut.on}">${lut.on ? 'LUT on' : 'No LUT'}</button>
        <select data-pxlm aria-label="LUT" ${lut.on ? '' : 'disabled'}>${lutChoices(o)}</select>
        <span class="small muted px-luth">${lut.on ? 'The picture is baked with the LUT.' : 'The picture stays as recorded (log / flat).'}</span>
        ${lut.on && lut.mode === 'upload' ? `<input type="file" accept=".cube" data-pxup aria-label=".cube file"><span class="small muted px-luth">${esc(lut.upname || 'none chosen')}</span>` : ''}</div>`);
    const tcS = SEC('timing', 'Timecode and relinking', `<div class="pxp-g">${segHtml('px-tf', 'Timecode in file', [['source', 'Source'], ['zero', 'Start at 00:00:00:00'], ['custom', 'Custom start']], o.tcfile, 'tcfile', (v) => lk && v !== 'source')}${o.tcfile === 'custom' ? `<label class="f px-fld">Start<input data-pxo="tcstart" value="${esc(o.tcstart)}" size="12" placeholder="01:00:00:00"></label>` : ''}</div>`,
      `For relinking in your editor${lk ? '. Edit and Avid proxies keep the source timecode so they relink to the originals.' : '.'}`);
    const bn = SEC('burnin', 'Burn-ins', `<div class="pxp-g">
        <div class="f px-fld"><span>Watermark</span><button type="button" class="btn px-ctl" data-pxwm aria-pressed="${o.wm.on}">${o.wm.on ? 'Watermark on' : 'Watermark off'}</button></div>
        <div class="f px-fld"><span>Link</span><label class="chk px-ctl"><input type="checkbox" data-pxlink ${o.link ? 'checked' : ''}> Move timecode and name together</label></div>
        <div class="f px-fld wf"><span>Quick place for <b id="px-qpl">${esc((o.items.find((x) => x.id === D.selItem) || {}).label || '')}</b></span><span class="px-spots px-ctl" role="group" aria-label="Quick place for the selected item">${SPOTS.map(([k, l]) => `<button type="button" class="btn" data-pxspot="${k}" title="${l}" aria-label="${l}"><i class="sp ${k}"></i></button>`).join('')}</span></div></div>
        <div class="px-items" id="px-items">${itemsHtml(o)}</div>`, 'Burned-in timecode and the watermark are visible on the picture. Drag an item on the picture, or type its position.');
    const est = inDialog ? '<div class="px-est small" id="px-est" aria-live="polite"></div>' : '';
    return `${tgt}${SEC('preset', 'Preset', `<div class="pcards px-tiles">${D.presets.map(tile).join('')}</div>`, 'Same names, same frame rate and timecode as the source. Only the picture size, codec, sound, LUT and what is burned in change.')}${out}${lutS}${tcS}${bn}${T.hook ? T.hook.html(o, T) : ''}${est}`;   /* SOLO: the 2T5 DIT+ Player adds Range / Output groups here (ui/solo.js) */
  }
  /* the Start box: the only thing that starts a job */
  function goHtml() {
    const dis = S.ro || !D.T.clips.length ? 'disabled' : '';
    return `<section class="panel pxp-go"><div class="px-est small" id="px-est" aria-live="polite"></div><div class="pxp-why why" id="px-why"></div><div class="pxp-acts"><button type="button" class="btn ghost" data-pxsave>Save as preset</button><span class="grow"></span><button type="button" class="btn" data-pxgo="queue" ${dis}>Add to queue</button><button type="button" class="btn pri" data-pxgo="now" ${dis}>Start now</button></div></section>`;
  }
  /* shared set-up: the clips, presets and LUTs, the last preset used, the form model */
  async function build(sel) {
    /* The clip list is filled only when the Clips page has been opened. From a card or from the Dailies tab it is read here, on demand. */
    if (window.DITSlate && !(sel && sel.clips && sel.clips.length) && !(sel && sel.hook) && !DITSlate.L.clips.length) { try { const j = await api('/library'); DITSlate.L.clips = j.clips || []; } catch (e) { /* the page then says which step is missing */ } }
    const T = targets(sel || {}); T.hook = sel && sel.hook; let pres = BUILTIN.slice(), luts = [], showId = '';
    if (DITQueue.state.known || T.hook) { try { const j = await api('/proxy-presets'); if ((j.presets || []).length) pres = j.presets.filter((p) => !p.internal && p.id !== 'player'); } catch (e) {} }
    if (sel && sel.presets) sel.presets.forEach((x) => { if (!pres.some((p) => p.id === x.id)) pres.push(x); });   /* SOLO: ProRes 422 / HQ, H.265 beside the three built-ins */
    try { const j = await api('/luts'); luts = (Array.isArray(j) ? j : j.luts || []).filter((l) => l && l.name); showId = (S.st && S.st.settings && S.st.settings.show_lut_id) || ''; } catch (e) {}
    const lastId = ls('dit-px-last', (sel && sel.defaultPreset) || 'dailies'); const start = pres.find((p) => p.id === lastId) || pres.find((p) => p.id === 'dailies') || pres[0];
    D = { T, presets: pres, luts, showId, o: full(start), dlg: null, img: null, selItem: 'tc', gl: null };
    if (T.hook && T.hook.init) T.hook.init(D.o, D);          /* SOLO: sound and LUT start from what the player is showing */
    return D;
  }
  function bind(root) { root.addEventListener('click', onClick); root.addEventListener('input', onInput); root.addEventListener('change', onInput); root.addEventListener('pointerdown', onPointer); root.addEventListener('keydown', onKey); }
  /* Anything that used to open the popup comes here: go to the Dailies tab with that selection carried over */
  async function open(sel) {
    sel = sel || {};
    if (sel.hook) return openDialog(sel);
    P.sel = sel; await show('dailies');
  }
  /* The Dailies page: the Before | After preview at the top (the content width, sticky under the header), the settings scroll beneath it */
  async function page(host) {
    await build(P.sel); D.page = true; D.root = host;
    host.innerHTML = `<div class="pxp-pvs" aria-label="Preview">${pvHtml()}</div><div class="pxp-set" id="px-set"></div>`;
    bind(host); paint(); first(D.T.clips[0]);
    if (window.DITRelink) DITRelink.dailiesNote(host, D.T.clips);
  }
  /* The Player's export panel (standalone Player page only: it has no Dailies tab) */
  async function openDialog(sel) {
    await build(sel); const T = D.T;
    const dlg = KIT.dialog({ title: sel.title || 'Make proxies / dailies', wide: true, html: '<div id="px-root"></div>', onclose: () => { D = null; } }); D.dlg = dlg;
    dlg.el.classList.add('px-solo');            /* SOLO: a settings drawer from the right edge (ui/solo.css) */
    const root = $('#px-root', dlg.el); D.root = root; paint(); bind(root);
    first(T.clips[0]);
  }
  function foot() {
    const j = D.job, H = D.T.hook; if (!D.dlg) return '';
    if (j) return `<div id="px-prog" data-qdlg="${j.id}"></div><div class="dlg-foot"><span class="why"></span>${H ? '<button type="button" class="btn" data-pxfinder>Show in Finder</button>' : ''}<button type="button" class="btn" data-dlg-x2>Close</button></div>`;
    return `<div class="dlg-foot"><span class="why" id="px-why"></span><button type="button" class="btn" data-dlg-x2>Close</button><button type="button" class="btn ghost" data-pxsave>Save as preset</button><button type="button" class="btn pri" data-pxgo="now" ${S.ro || !D.T.clips.length ? 'disabled' : ''}>${esc((H && H.label) || 'Export')}</button></div>`;
  }
  /* a selector for the focused control, so a repaint can give the focus back */
  function fkey(el) {
    for (const a of ['pxo', 'pxit', 'pxp', 'pxlut', 'pxwm', 'pxspot', 'pxlink', 'pxlm', 'pxclear', 'pxsave', 'pxgo']) { if (el.dataset && el.dataset[a] !== undefined) return `${el.tagName.toLowerCase()}[data-${a === 'pxit' ? 'pxit' : a}="${el.dataset[a]}"]` + (el.type === 'radio' ? `[value="${el.value}"]` : ''); }
    return null;
  }
  function paint() {
    const root = D.root; if (!root) return;
    if (D.job && D.dlg) { root.innerHTML = `<p class="nle-lead">${D.T.hook ? 'Exporting. You can close this panel: the export keeps running.' : 'Job started. It is also in the queue on the Offload page and in the header.'}${D.skipped ? ` ${D.skipped} clip${D.skipped > 1 ? 's are' : ' is'} on the other Mac and was skipped.` : ''}</p>${foot()}`; const e = $('#px-prog', root); const jj = DITQueue.jobs().find((x) => String(x.id) === String(D.job.id)) || D.job; e.innerHTML = DITQueue.jobHtml(jj, { dialog: true, open: true }); e.dataset.qdlg = D.job.id; return; }
    const act = document.activeElement, fk = act && root.contains(act) ? fkey(act) : null, wy = window.scrollY, y = D.dlg ? D.dlg.el.scrollTop : 0;
    if (D.page) $('#px-set', root).innerHTML = formHtml(D.o, D.T) + goHtml(); else root.innerHTML = pvHtml() + formHtml(D.o, D.T, true) + foot();
    if (D.dlg) D.dlg.el.scrollTop = y; else window.scrollTo(0, wy);
    if (fk) { const n = $(fk, root); if (n) n.focus({ preventScroll: true }); }
    draw(); estimate();
  }
  async function first(c) {
    if (!c || !D) return; D.first = c;
    const bs = c.base || `/clips/${idOf(c)}`;               /* SOLO: a Player clip carries its own route base */
    try { const j = await api(`${bs}/play`); D.view_lut = j.view_lut; D.curve = j.camera_log; D.rec709 = !!j.rec709; D.baked = !!j.view_lut_baked; if (j.width && j.height) { const sq = window.DITPlayer ? DITPlayer.squeezeFor(j, c) : 1; D.par = Math.min(2.4, Math.max(1, j.width * sq / j.height)); } } catch (e) {}
    const src = c.offline && c.job_id != null ? `/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}` : `/api${bs}/frame?f=0&w=640`; D.img = new Image();      /* an offline clip previews as Media Offline, never a stale frame */ D.img.crossOrigin = 'anonymous';
    D.img.onload = () => { if (D) draw(); }; D.img.onerror = () => { if (D) { D.img = null; draw(); } }; D.img.src = src; draw();
  }
  /* before / after: the first frame as it is, and with the LUT and the burn-in (the LUT on the GPU, the burn-in as overlay items in % of the frame) */
  async function lutFor() {
    const o = D.o; if (!o.lut.on) return null; if (o.lut.mode === 'upload') return o.lut.up ? DITGL.parseCube(o.lut.up) : null;
    let it; if (o.lut.mode === 'show') it = D.luts.find((l) => l.show || l.id === D.showId); else if (o.lut.mode === 'file') it = D.luts.find((l) => l.id === o.lut.file); else { const id = typeof D.view_lut === 'object' && D.view_lut ? D.view_lut.id : D.view_lut; it = D.luts.find((l) => l.id === id || l.name === id); }
    if (!it || it.dim === 1) return null; const key = it.id || it.name; if (D.lutKey === key) return D.lutParsed; try { const t = await (await fetch(it.url || it.src || '/api/luts/' + key + '.cube')).text(); D.lutKey = key; D.lutParsed = DITGL.parseCube(t); } catch (e) { D.lutParsed = null; } return D.lutParsed;
  }
  async function draw() {
    if (!D || !D.root) return; const af = $('#px-after', D.root); if (!af) return;
    { const pw = $('#px-pvw', D.root); if (pw) pw.style.setProperty('--par', String(D.par || 1.7778)); }          /* the preview has the clip's desqueezed shape (the player's squeeze choice) */
    if (D.img && D.img.complete && D.img.naturalWidth) { $('.px-raw', af).src = D.img.src; }
    const cv = $('canvas', af), raw = $('.px-raw', af), note = $('#px-pvn', D.root); const lp = await lutFor(); if (!D || !D.root) return;
    let gl = D.gl; if (!gl || D.glc !== cv) { try { cv.width = 640; cv.height = 360; gl = D.gl = DITGL.create(cv); D.glc = cv; } catch (e) { gl = D.gl = null; } }
    if (lp && gl && D.img && D.img.complete && D.img.naturalWidth) { gl.setLut(lp); gl.draw(D.img, { lut: true, mode: 'none', curve: 0 }); cv.hidden = false; raw.hidden = true; af.classList.remove("empty"); note.textContent = 'The preview shows the LUT and the burn-in as they will look.'; }
    else { const has = !!(D.img && D.img.complete && D.img.naturalWidth); cv.hidden = true; raw.hidden = !has; af.classList.toggle("empty", !has);
      if (D.o.lut.on && gl && D.o.lut.mode === 'auto' && (D.rec709 || D.baked)) note.textContent = D.baked ? 'This clip already went through the camera maker\'s own Rec.709 conversion, so it needs no LUT. The picture stays as it is.' : 'This clip is already Rec.709 (the file says so), so it needs no LUT. The picture stays as recorded.';
      else if (D.o.lut.on && gl) note.innerHTML = 'The LUT for this clip could not be found, so the preview shows no LUT. <button type="button" class="linkbtn px-chlut" data-pxchoose>Choose LUT</button>';
      else note.textContent = D.o.lut.on ? 'The LUT preview needs WebGL2; the file is still made with the LUT.' : (D.img ? 'No LUT: the picture stays as recorded.' : 'No frame yet from the server for the preview.'); }
    overlay();
  }
  function overlay() {
    const af = $('#px-after', D.root), ov = $('#px-ov', af), fh = af.clientHeight || 270, c = D.first || {}, o = D.o; { const q = $('#px-qpl', D.root), cur = o.items.find((x) => x.id === D.selItem); if (q && cur) q.textContent = cur.label; }
    ov.innerHTML = o.items.filter((it) => it.on && (it.id === 'tc' ? o.burn !== 'off' : o.wm.on)).map((it) => `<div class="px-it${D.selItem === it.id ? ' sel' : ''}" tabindex="0" data-it="${it.id}" style="${itemStyle(it, fh)}" role="button" aria-label="${it.label}: drag, or arrow keys to move">${esc(itemText(it, c, o))}${D.selItem === it.id ? '<i class="px-rs" data-rs aria-hidden="true"></i>' : ''}</div>`).join('') + '<i class="px-snap v" hidden></i><i class="px-snap h" hidden></i>';
  }
  /* the full size view: the same picture (a bigger frame from the server, the LUT on the GPU) and the burn-in drawn for that size, fitted to the window. Esc, a click or Close brings you back. */
  async function zoom() {
    if (!D || document.querySelector('.px-lb')) return; const af = $('#px-after', D.root); if (!af || af.classList.contains('empty')) return;
    const back = document.activeElement, par = D.par || 1.7778, c = D.first || {}, o = D.o, bs = c.base || `/clips/${idOf(c)}`;
    const lb = document.createElement('div'); lb.className = 'px-lb'; lb.setAttribute('role', 'dialog'); lb.setAttribute('aria-modal', 'true'); lb.setAttribute('aria-label', 'Preview, full size'); lb.tabIndex = -1;
    lb.innerHTML = '<button type="button" class="btn px-lbx" data-lbx>Close</button><div class="px-fr px-lbf"><div class="px-ov"></div></div>';
    document.body.appendChild(lb); const fr = $('.px-lbf', lb), ov = $('.px-ov', lb), x = $('[data-lbx]', lb); let gone = false;
    const fit = () => { const w = Math.max(160, Math.min(lb.clientWidth - 24, (lb.clientHeight - 64) * par)), h = w / par; fr.style.width = w + 'px'; fr.style.height = h + 'px';
      ov.innerHTML = o.items.filter((it) => it.on && (it.id === 'tc' ? o.burn !== 'off' : o.wm.on)).map((it) => `<div class="px-it px-it-static" style="${itemStyle(it, h)}">${esc(itemText(it, c, o))}</div>`).join(''); };
    const close = () => { if (gone) return; gone = true; window.removeEventListener('resize', fit); document.removeEventListener('keydown', key, true); lb.remove(); if (back && back.focus && document.contains(back)) back.focus(); };
    const key = (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopImmediatePropagation(); close(); } else if (e.key === 'Tab') { e.preventDefault(); x.focus(); } };
    document.addEventListener('keydown', key, true); window.addEventListener('resize', fit); lb.addEventListener('click', close); fit(); x.focus();
    const big = new Image(); big.crossOrigin = 'anonymous'; const lp = await lutFor(); if (gone) return;
    const put = (im) => { if (gone) return; let ok = false;
      if (lp) { try { const cv = document.createElement('canvas'); cv.width = im.naturalWidth || 1280; cv.height = im.naturalHeight || 720; const g = DITGL.create(cv); if (g) { g.setLut(lp); g.draw(im, { lut: true, mode: 'none', curve: 0 }); cv.className = 'px-lbm'; fr.insertBefore(cv, ov); ok = true; } } catch (e) { /* the plain picture below */ } }
      if (!ok) { im.className = 'px-lbm'; im.alt = ''; fr.insertBefore(im, ov); } fr.classList.remove('empty'); };
    big.onload = () => put(big); big.onerror = () => { big.onerror = null; if (D && D.img && D.img.src) big.src = D.img.src; }; big.src = `/api${bs}/frame?f=0&w=1920`;
  }
  function estimate() {
    const e = $('#px-est', D.root); if (!e) return; const n = D.T.clips.length, P = DITPower.state, bat = P.pct != null && !P.charging ? ` On battery (${P.pct}%): ${P.pct < P.floor ? 'a heavy job waits below ' + P.floor + '% unless you press Start now in the queue.' : 'the queue shows the job\'s battery cost once it is running.'} Power saver mode ${DITPower.on() ? 'is on' : 'is off'}.` : '';
    e.textContent = `${n} clip${n === 1 ? '' : 's'} will be made.${bat}`;
  }
  const setIt = (id, k, v) => { const it = D.o.items.find((x) => x.id === id); if (!it) return; it[k] = v; };
  function remember() { lsSet('dit-px-opt-' + D.o.id, { res: D.o.res, codec: D.o.codec, audio: D.o.audio, tcfile: D.o.tcfile, tcstart: D.o.tcstart, burn: D.o.burn, link: D.o.link, lut: { on: D.o.lut.on, mode: D.o.lut.mode, file: D.o.lut.file }, wm: D.o.wm, items: D.o.items }); lsSet('dit-px-last', D.o.id); }
  function onClick(e) {
    if (e.target.closest('#px-after') && !e.target.closest('.px-it')) return zoom();       /* a click on the picture opens the full size view (a click on a burn-in item selects it) */
    const b = e.target.closest('button'); if (!b) return; const o = D.o;
    if (b.dataset.pxzoom !== undefined) return zoom();
    if (b.dataset.pxchoose !== undefined) { const s = $('[data-pxlm]', D.root); if (s) { s.scrollIntoView({ block: 'center' }); s.focus(); try { if (s.showPicker) s.showPicker(); } catch (x) { /* the list opens on a key press */ } } return; }
    if (b.dataset.pxp) { const p = D.presets.find((x) => x.id === b.dataset.pxp); D.o = full(p); lsSet('dit-px-last', p.id); return paint(); }
    if (b.dataset.pxlut !== undefined) { o.lut.on = !o.lut.on; remember(); return paint(); }
    if (b.dataset.pxwm !== undefined) { o.wm.on = !o.wm.on; remember(); return paint(); }
    if (b.dataset.pxspot) { const sp = SPOTS.find((s) => s[0] === b.dataset.pxspot), it = o.items.find((x) => x.id === D.selItem); if (it) { moveTo(it, sp[2], sp[3]); remember(); paint(); } return; }
    if (b.dataset.pxclear !== undefined) { P.sel = {}; if (window.DITSlate) DITSlate.L.sel = new Set(); D.T = targets({}); D.first = null; paint(); first(D.T.clips[0]); return; }
    if (b.dataset.pxc) { return colorPop(b); }
    if (b.dataset.pxgo) return go(b.dataset.pxgo === 'queue');
    if (b.dataset.pxsave !== undefined) return savePreset();
    if (b.dataset.pxfinder !== undefined && D.T.hook) return D.T.hook.reveal(D.job);
    if (b.dataset.dlgX2 !== undefined) D.dlg.close();
  }
  function moveTo(it, x, y) { const dx = x - it.x, dy = y - it.y; it.x = clamp(x, 0, 100); it.y = clamp(y, 0, 100); if (D.o.link && ['tc', 'name'].includes(it.id)) { const m = D.o.items.find((q) => q.id === (it.id === 'tc' ? 'name' : 'tc')); if (m) { m.x = clamp(m.x + dx, 0, 100); m.y = clamp(m.y + dy, 0, 100); } } }
  function onInput(e) {
    const t = e.target, o = D.o; if (!t.dataset) return;
    if (t.dataset.pxo !== undefined) { if (e.type !== 'change' && t.tagName !== 'INPUT') return; if (t.type === 'radio' && !t.checked) return; o[t.dataset.pxo] = t.value; remember(); return (e.type === 'change' ? paint() : null); }
    if (t.dataset.pxit) { const [id, k] = t.dataset.pxit.split(':'); let v = t.type === 'checkbox' ? t.checked : t.type === 'number' || t.type === 'range' ? +t.value : t.value; if (t.type === 'range') { const out = t.parentNode.querySelector('output'); if (out) out.textContent = v + '%'; }
      if (t.type === 'number' && k === 'x') { const it = o.items.find((q) => q.id === id); moveTo(it, v, it.y); } else if (t.type === 'number' && k === 'y') { const it = o.items.find((q) => q.id === id); moveTo(it, it.x, v); } else setIt(id, k, v);
      D.selItem = id; remember(); if (e.type === 'change' && (t.type === 'checkbox' || t.tagName === 'SELECT')) return paint(); return overlay(); }
    if (t.dataset.pxlm !== undefined && e.type === 'change') { const v = t.value; if (v === 'auto' || v === 'upload' || v === 'show') o.lut.mode = v; else { o.lut.mode = 'file'; o.lut.file = v.slice(5); } remember(); return paint(); }
    if (t.dataset.pxup !== undefined && e.type === 'change' && t.files[0]) { const f = t.files[0]; f.text().then((x) => { o.lut.up = x; o.lut.upname = f.name; paint(); }); return; }
    if (t.dataset.pxlink !== undefined) { o.link = t.checked; remember(); }
  }
  function onKey(e) {
    const it = e.target.closest && e.target.closest('.px-it'); if (!it || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return; e.preventDefault(); const q = D.o.items.find((x) => x.id === it.dataset.it), st = e.shiftKey ? 5 : .5;
    moveTo(q, q.x + (e.key === 'ArrowRight' ? st : e.key === 'ArrowLeft' ? -st : 0), q.y + (e.key === 'ArrowDown' ? st : e.key === 'ArrowUp' ? -st : 0)); D.selItem = q.id; remember(); overlay(); const n = $(`.px-it[data-it="${q.id}"]`, D.root); if (n) n.focus(); const row = $(`[data-ir="${q.id}"]`, D.root); if (row) { $(`[data-pxit="${q.id}:x"]`, row).value = q.x.toFixed(1); $(`[data-pxit="${q.id}:y"]`, row).value = q.y.toFixed(1); }
  }
  /* drag an item on the preview, resize with the corner handle; snaps to the centre lines and the 5 % safe-area lines */
  function onPointer(e) {
    const n = e.target.closest && e.target.closest('.px-it'); if (!n) return; const af = $('#px-after', D.root), r = af.getBoundingClientRect(), o = D.o, it = o.items.find((x) => x.id === n.dataset.it); D.selItem = it.id;
    const rs = e.target.closest('[data-rs]'), x0 = e.clientX, y0 = e.clientY, ox = it.x, oy = it.y, os = it.size, W = r.width, H = r.height; let moved = false; e.preventDefault(); overlay(); const nn = $(`.px-it[data-it="${it.id}"]`, D.root); if (nn) nn.focus();
    const mv = (ev) => {
      moved = true; const dx = (ev.clientX - x0) / W * 100, dy = (ev.clientY - y0) / H * 100;
      if (rs) { it.size = clamp(os + dy * .6, 1, 20); } else {
        let nx = ox + dx, ny = oy + dy; const el = $(`.px-it[data-it="${it.id}"]`, D.root), w = el ? el.offsetWidth / W * 100 : 10, h = el ? el.offsetHeight / H * 100 : 5; let sv = null, sh = null;
        [[nx, 0], [nx + w / 2, w / 2], [nx + w, w]].forEach(([p, off]) => [5, 50, 95].forEach((l) => { if (sv == null && Math.abs(p - l) < 1.2) { nx = l - off; sv = l; } }));
        [[ny, 0], [ny + h / 2, h / 2], [ny + h, h]].forEach(([p, off]) => [5, 50, 95].forEach((l) => { if (sh == null && Math.abs(p - l) < 1.2) { ny = l - off; sh = l; } }));
        moveTo(it, nx, ny); const s1 = $('.px-snap.v', D.root), s2 = $('.px-snap.h', D.root); if (s1) { s1.hidden = sv == null; if (sv != null) s1.style.left = sv + '%'; } if (s2) { s2.hidden = sh == null; if (sh != null) s2.style.top = sh + '%'; }
      }
      const el = $(`.px-it[data-it="${it.id}"]`, D.root); if (el) { el.setAttribute('style', itemStyle(it, H)); if (o.link && !rs) overlay(); }
    };
    const up = () => { document.removeEventListener('pointermove', mv); document.removeEventListener('pointerup', up); remember(); if (moved) { overlay(); const row = $(`[data-ir="${it.id}"]`, D.root); if (row) ['x', 'y', 'size'].forEach((k) => { const f = $(`[data-pxit="${it.id}:${k}"]`, row); if (f) f.value = (+it[k]).toFixed(1); }); } };
    document.addEventListener('pointermove', mv); document.addEventListener('pointerup', up);
  }
  /* in-app color picker: swatches (black, white, the app accent), the last colors used, a hex field and three square sliders */
  function colorPop(btn) {
    const old = document.querySelector('.px-cp'); if (old) old.remove(); const o = D.o, it = o.items.find((x) => x.id === btn.dataset.pxi), key = btn.dataset.pxc; let cur = it[key];
    const acc = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#35D0FF', rec = ls('dit-px-recent', []), sw = ['#000000', '#FFFFFF', acc.length === 7 ? acc.toUpperCase() : '#35D0FF'].concat(rec.filter((c) => !['#000000', '#FFFFFF'].includes(c))).slice(0, 10);
    const el = document.createElement('div'); el.className = 'px-cp'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', 'Color');
    const rgb = (h) => { const n = parseInt(h.slice(1), 16); return [n >> 16, (n >> 8) & 255, n & 255]; }, hx = (r, g, b) => '#' + [r, g, b].map((v) => clamp(Math.round(v), 0, 255).toString(16).padStart(2, '0')).join('').toUpperCase();
    const put = (h) => { cur = h; it[key] = h; el.querySelector('.hex').value = h; const [r, g, b] = rgb(h); ['r', 'g', 'b'].forEach((c, i) => { el.querySelector('.' + c).value = [r, g, b][i]; }); btn.querySelector('i').style.background = h; overlay(); };
    el.innerHTML = `<div class="px-sw">${sw.map((c) => `<button type="button" class="px-s" data-c="${c}" aria-label="${c}" style="background:${c}"></button>`).join('')}</div><label class="f">Hex<input class="hex" value="${cur}" size="8" maxlength="7" autocomplete="off"></label>${['r', 'g', 'b'].map((c, i) => `<label class="pl-sl"><span>${c.toUpperCase()}</span><input type="range" class="${c}" min="0" max="255" value="${rgb(/^#[0-9a-f]{6}$/i.test(cur) ? cur : '#000000')[i]}"><output></output></label>`).join('')}<button type="button" class="btn pri" data-done>Done</button>`;
    const host = D.dlg ? D.dlg.el : D.root, sy = D.dlg ? D.dlg.el.scrollTop : 0; host.appendChild(el); const rc = btn.getBoundingClientRect(), dr = host.getBoundingClientRect(); el.style.left = Math.max(8, Math.min(dr.width - 250, rc.left - dr.left)) + 'px'; el.style.top = Math.max(8, rc.bottom - dr.top + 4 + sy) + 'px';
    const fin = () => { const r2 = ls('dit-px-recent', []).filter((c) => c !== cur); r2.unshift(cur); lsSet('dit-px-recent', r2.slice(0, 8)); remember(); el.remove(); document.removeEventListener('mousedown', off, true); btn.focus(); };
    const off = (ev) => { if (!el.contains(ev.target) && ev.target !== btn && !btn.contains(ev.target)) fin(); };
    el.addEventListener('click', (ev) => { const s = ev.target.closest('[data-c]'); if (s) put(s.dataset.c); if (ev.target.closest('[data-done]')) fin(); });
    el.addEventListener('input', (ev) => { const t = ev.target; if (t.classList.contains('hex')) { if (/^#[0-9a-f]{6}$/i.test(t.value)) { cur = t.value.toUpperCase(); it[key] = cur; btn.querySelector('i').style.background = cur; overlay(); } } else if (t.type === 'range') { put(hx(+el.querySelector('.r').value, +el.querySelector('.g').value, +el.querySelector('.b').value)); } });
    el.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); fin(); } }, true); setTimeout(() => document.addEventListener('mousedown', off, true), 0); el.querySelector('.hex').focus();
  }
  /* the form -> the server's preset schema (docs/player-api.md); x / y / size are % of the OUTPUT frame, the corner of the item is the anchor */
  const styleOf = (it) => ({ x_pct: +(+it.x).toFixed(2), y_pct: +(+it.y).toFixed(2), anchor: 'tl', scale_pct: +(+it.size).toFixed(2), text_color: it.color, text_opacity: it.op, bg: it.bg, bg_color: it.bgc, bg_opacity: it.bgop, padding_pct: +it.pad, outline: !!it.outline });
  async function preset() {
    const o = D.o, tc = o.items.find((i) => i.id === 'tc'); const lut = { on: o.lut.on, source: 'auto' };
    if (o.lut.on) { if (o.lut.mode === 'show') lut.source = 'show'; else if (o.lut.mode === 'file') { lut.source = 'file'; lut.file_id = o.lut.file; } else if (o.lut.mode === 'upload') { if (!o.lut.up) throw new Error('Choose the .cube file first.'); const r = await api('/luts', { name: o.lut.upname || 'Uploaded LUT', cube: o.lut.up }); lut.source = 'file'; lut.file_id = (r.lut || {}).id; } }
    return { name: o.name, codec: o.codec, res: resTo(o.res), audio: o.audio, lut, tc_track: { mode: o.tcfile, start: o.tcfile === 'custom' ? o.tcstart : undefined }, tc_burn: Object.assign({ mode: o.burn }, styleOf(tc)),
      watermark: { on: o.wm.on, link: o.link, items: o.wm.on ? o.items.filter((it) => it.on && it.id !== 'tc').map((it) => Object.assign({ field: it.field, text: it.text }, styleOf(it))) : [] }, avid: o.avid, ale: o.ale };
  }
  async function go(queue) {
    const o = D.o, T = D.T, why = $("#px-why", D.root); if (D.busy) return; why.textContent = ""; D.busy = true;
    try {
      const pr = await preset(), body = { clip_ids: T.roll != null ? undefined : T.clips.map(idOf), roll: T.roll, preset: Object.assign({ base: ['edit', 'avid', 'dailies'].includes(o.id) ? o.id : undefined }, pr), dest: { mode: 'default' }, top: !queue };
      const H = T.hook, send = H ? H.body(o, T, pr) : body;   /* SOLO: the same preset form, sent to the Player export route in its own body */
      const r = await api(H ? H.url(T) : '/proxies', send); remember(); if (!D.dlg) { DITQueue.state.known = true; await DITQueue.load(true); toast(queue ? "Added to the queue" : "Started", 2200); return; } D.job = typeof r.job === 'object' && r.job ? r.job : (r.jobs && r.jobs[0]) ? r.jobs[0] : { id: r.job_id || r.job || r.id }; D.skipped = r.skipped_other_mac && (r.skipped_other_mac.length != null ? r.skipped_other_mac.length : +r.skipped_other_mac) || 0; DITQueue.state.known = true; await DITQueue.load(true); paint(); toast(queue ? 'Added to the queue' : 'Started', 2200);
    } catch (e) { why.textContent = e.message; } finally { if (D) D.busy = false; }
  }
  async function savePreset() {
    const nm = (prompt0() || '').trim(); if (!nm) return;
    try { const pr = await preset(); const r = await api('/proxy-presets', Object.assign({}, pr, { name: nm })); const p = r.preset || Object.assign({ id: 'custom-' + nm.toLowerCase().replace(/[^a-z0-9]+/g, '-') }, pr, { name: nm }); D.presets.push(p); D.o = full(p); lsSet('dit-px-last', p.id); D.nameAsk = false; paint(); toast('Preset saved: ' + nm, 2200); } catch (e) { $('#px-why', D.root).textContent = e.message; }
  }
  /* no window.prompt: a small in-dialog name field */
  function prompt0() { const e = $('#px-why', D.root); if (!D.nameAsk) { D.nameAsk = true; e.innerHTML = `<input id="px-nm" placeholder="Preset name" size="16" maxlength="40" autocomplete="off"> <button type="button" class="btn" data-pxsave2>Save</button>`; $('#px-nm', D.root).focus(); return ''; } return ($('#px-nm', D.root) || {}).value; }
  document.addEventListener('click', (e) => {
    const t = e.target; if (!t.closest) return;
    const s2 = t.closest('[data-pxsave2]'); if (s2 && D) { savePreset(); return; }
    const mk = t.closest('[data-a="mkproxy"]'); if (mk) { e.stopPropagation(); e.preventDefault(); open({ roll: +mk.dataset.id, label: 'this card' }); return; }
    const bp = t.closest('[data-bproxy]'); if (bp) { e.stopPropagation(); e.preventDefault(); open({}); return; }
  }, true);
  return { open, page };
})();

/* Settings (More, System): "Make dailies after offload" with a preset picker (off by default), "Power saver mode" with its floor slider inside the details */
(() => {
  if (typeof VIEWS === 'undefined') return; const s0 = VIEWS.system;
  VIEWS.system = async () => {
    await s0(); const m = $('#main'); let pres = [{ id: 'dailies', name: 'Review dailies' }, { id: 'edit', name: 'Edit proxies' }, { id: 'avid', name: 'Avid proxies' }];
    if (DITQueue.state.known) { try { const j = await api('/proxy-presets'); pres = (j.presets || []).filter((p) => !p.internal && p.id !== 'player'); } catch (e) {} }
    await DITPower.read();
    const sv = DITPower.sv, st = DITPower.state, listed = (k) => !!(S.st && S.st.settings && k in S.st.settings), keep = (k) => (listed(k) || st.srv ? '' : ' <span class="muted small">(kept in this browser until the server lists it)</span>');
    const auto = sv('auto_dailies_preset', ''), h = document.createElement('div'); h.id = 'px-set-host'; const ro = S.ro ? 'disabled' : '';
    h.innerHTML = `<h2 class="sec">Proxies, dailies and power</h2><div class="panel px-set">
      <label class="chk"><input type="checkbox" data-pxs="dailies_on" ${auto ? 'checked' : ''} ${ro}> <b>Make dailies after offload</b></label>${keep('auto_dailies_preset')}
      <div class="row"><label class="f">Preset<select data-pxs="dailies_preset" ${ro}>${pres.map((p) => `<option value="${esc(p.id)}" ${(auto || sv('dailies_preset', 'dailies')) === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select></label></div>
      <div class="muted small">Off by default. When it is on, every finished offload queues one job with this preset. Same names, same frame rate and timecode as the source.</div>
      <hr class="px-hr"><label class="chk"><input type="checkbox" data-pxs="power_on" ${DITPower.manual() ? 'checked' : ''} ${ro}> <b>Power saver mode</b></label>${keep('power_saver')}
      <div class="muted small">Lighter screen: no moving zebra stripes, slower refresh when nothing is happening, heavy proxy jobs wait below the battery floor. It also switches itself on while the Mac is unplugged or macOS Low Power Mode is on${DITPower.on() ? ' (on now: ' + esc(DITPower.why()) + ')' : ''}.</div>
      <label class="chk"><input type="checkbox" data-pxs="power_auto" ${DITPower.auto() ? 'checked' : ''} ${ro}> Switch on by itself when unplugged or in Low Power Mode</label>
      <details class="sec2"><summary>Battery floor</summary><label class="pl-sl"><span>Heavy jobs wait while the battery is below</span><input type="range" min="10" max="60" step="5" value="${st.floor}" data-pxs="floor" aria-label="Battery floor in percent" ${ro}><output>${st.floor}%</output></label></details></div>`;
    m.appendChild(h);
    h.addEventListener('change', (e) => {
      const t = e.target, k = t.dataset && t.dataset.pxs; if (!k) return; const sel = $('[data-pxs="dailies_preset"]', h);
      if (k === 'dailies_on') setSetting('auto_dailies_preset', t.checked ? sel.value : ''); else if (k === 'dailies_preset') { if ($('[data-pxs="dailies_on"]', h).checked) setSetting('auto_dailies_preset', t.value); else setSetting('dailies_preset', t.value); }
      else if (k === 'power_on') DITPower.setPower({ on: t.checked }); else if (k === 'power_auto') DITPower.setPower({ auto: t.checked }); else if (k === 'floor') DITPower.setPower({ floor_pct: +t.value });
      toast('Saved', 1200);
    });
    h.addEventListener('input', (e) => { const t = e.target; if (t.type === 'range') { const o = t.parentNode.querySelector('output'); if (o) o.textContent = t.value + '%'; } });
  };
})();
