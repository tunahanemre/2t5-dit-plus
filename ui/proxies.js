'use strict';
/* Make proxies / dailies (look A): the dialog, the queue panel, the header indicators, the Settings switches, Power saver mode.
   "Same names, same frame rate and timecode as the source": the dialog changes only the picture size, codec, sound, LUT and what is burned in.
   Server routes (backend branch feature/player-api): GET/POST /proxy-presets · POST /proxies {clip_ids | roll, preset, queue} · GET /proxy-jobs · GET /queue · POST /queue/<id>/move|pause|resume|cancel|retry|stop|start
   · POST /queue/all/pause|resume|stop. Fields a route does not send render nothing. No native dialog; Cancel has Undo, Stop has Resume.
   Progress comes over the existing push channels when the live stream or /api/state carries `proxy_queue` (the plain `queue` there is the offload queue) (live.js calls DITQueue.push), otherwise a slow poll: 1.5 s while a job runs, 15 s idle, none while the tab is hidden, three times slower in Power saver mode.
   Uses $, $$, esc, api, fb, toast, undoMsg, KIT, S, VIEWS, DITSlate. */
const DITPower = (() => {
  const KEY = 'dit-power', st = { charging: true, pct: null, runtime: null, low: false, floor: 30 };
  const get = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch (e) { return {}; } };
  const set = (o) => { try { localStorage.setItem(KEY, JSON.stringify(Object.assign(get(), o))); } catch (e) {} };
  const sv = (k, d) => { const s = typeof S !== 'undefined' && S.st && S.st.settings; if (s && k in s) return s[k]; const v = get()[k]; return v == null ? d : v; };
  const manual = () => !!sv('power_saver', false), auto = () => sv('power_saver_auto', true) !== false;
  const unplugged = () => st.pct != null && !st.charging;
  /* Power saver is on when the switch is on, or automatically when the Mac runs on battery or macOS Low Power Mode is on */
  const on = () => manual() || (auto() && (unplugged() || st.low));
  const why = () => (manual() ? 'switched on' : unplugged() ? 'on battery' : st.low ? 'Low Power Mode is on' : '');
  async function read() {
    const b = typeof S !== 'undefined' && S.st && S.st.battery;
    if (b) { st.pct = b.pct == null ? null : +b.pct; st.charging = b.charging !== false; st.runtime = b.runtime_min == null ? null : +b.runtime_min; st.low = !!(b.low_power || b.low_power_mode); if (b.floor != null) st.floor = +b.floor; }
    else if (navigator.getBattery) { try { const x = await navigator.getBattery(); st.pct = Math.round(x.level * 100); st.charging = x.charging; st.runtime = x.dischargingTime && isFinite(x.dischargingTime) ? Math.round(x.dischargingTime / 60) : null; } catch (e) {} }
    paint();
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
  document.addEventListener('click', (e) => { if (e.target.closest && e.target.closest('#px-leaf')) { const v = !manual(); setSetting('power_saver', v); toast(v ? 'Power saver mode on' : (unplugged() && auto() ? 'Power saver mode is off, but it switches itself on while the Mac is unplugged' : 'Power saver mode off'), 2600); setTimeout(paint, 80); } });
  setInterval(() => { if (!document.hidden) read(); }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) read(); });
  setTimeout(read, 800);
  return { on, why, state: st, manual, auto, read, paint, rt, sv };
})();

/* a setting the server may not list yet: sent to the server when it does, kept in this browser until then */
function setSetting(k, v) {
  const lst = S.st && S.st.settings && k in S.st.settings;
  if (lst) { api('/settings', { [k]: v }).then(() => { S.st.settings[k] = v; }).catch((e) => toast(e.message, 4000)); } else { try { const o = JSON.parse(localStorage.getItem('dit-power') || '{}'); o[k] = v; localStorage.setItem('dit-power', JSON.stringify(o)); } catch (e) {} }
  if (S.st && S.st.settings) S.st.settings[k] = v; DITPower.paint();
  return lst;
}

const DITQueue = (() => {
  const Q = { known: false, jobs: [], pausedAll: false, offload: false, at: 0, sse: 0, open: new Set(), timer: null, busy: false };
  const fbytes = (n) => (n == null ? '' : fb(n));
  const clock = (s) => { if (s == null) return ''; s = Math.round(s); return s >= 3600 ? Math.floor(s / 3600) + ':' + String(Math.floor(s % 3600 / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0') : Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0'); };
  const STATE = { running: 'Running', queued: 'Queued', paused: 'Paused', stopped: 'Stopped', done: 'Done', failed: 'Needs attention', cancelled: 'Cancelled', waiting_battery: 'Waiting for battery', paused_offload: 'Paused while a card offloads' };
  const WHY = { no_space: 'The drive is full.', decoder_missing: 'The decoder for this camera format is not installed on this Mac.', source_missing: 'The source file is not on a drive that is plugged in.', verify_failed: 'The new file does not match the source, so it was not kept.', cancelled: 'Cancelled.' };
  const reason = (c) => esc(c.error_text || WHY[c.error] || c.error || 'It did not finish.');
  const pct = (f) => Math.round(Math.max(0, Math.min(1, +f || 0)) * 100);
  const bar = (f, cls) => `<span class="bar ${cls || ''}"><i style="width:${pct(f)}%"></i></span>`;
  const vchip = (ok, t) => `<span class="chip ${ok === true ? 'ok' : ok === false ? 'bad' : ''}">${ok === true ? '&#10003; ' : ok === false ? '&times; ' : ''}${t}</span>`;

  function clipRow(c) {
    const v = c.verify, vs = v ? `${vchip(v.name, 'name')}${vchip(v.fps, 'fps')}${vchip(v.tc, 'TC')}${vchip(v.frames, 'frames')}` : '';
    const st = c.state === 'failed' ? `<span class="chip bad">failed</span>` : c.state === 'done' ? `<span class="chip ok">verified</span>` : c.state === 'running' ? '<span class="chip">encoding</span>' : `<span class="chip">${esc(c.state || 'waiting')}</span>`;
    return `<div class="qc ${c.state === 'failed' ? 'bad' : ''}"><b class="mono">${esc(c.name || c.rel)}</b>${st}${c.state === 'running' || c.frac != null && c.state !== 'done' ? bar(c.frac) : ''}<span class="qv">${vs}</span>${c.state === 'failed' ? `<span class="qw small">${reason(c)}</span>` : ''}</div>`;
  }
  function jobHtml(j, o) {
    o = o || {}; const st = j.state || 'queued', total = j.total || (j.clips || []).length, done = j.done == null ? (j.clips || []).filter((c) => c.state === 'done').length : j.done, f = j.frac != null ? j.frac : (total ? done / total : 0), cur = j.current;
    const failed = (j.clips || []).filter((c) => c.state === 'failed'), isOpen = Q.open.has(j.id) || o.open;
    const chip = `<span class="chip ${st === 'done' ? 'ok' : st === 'failed' ? 'bad' : st === 'running' ? 'run' : st === 'waiting_battery' || st === 'paused_offload' ? 'warn' : ''}">${esc(STATE[st] || st)}</span>`;
    const ro = S.ro ? 'disabled' : '', b = (a, t, c) => `<button type="button" class="btn${c ? ' ' + c : ''}" data-qa="${a}" data-id="${j.id}" ${ro}>${t}</button>`;
    const acts = [];
    if (st === 'running') acts.push(b('pause', 'Pause'), b('stop', 'Stop'));
    if (st === 'queued') acts.push(b('top', 'Move to top'), b('pause', 'Pause'));
    if (st === 'paused') acts.push(b('resume', 'Resume'));
    if (st === 'stopped') acts.push(b('resume', 'Resume', 'pri'));
    if (st === 'waiting_battery') acts.push(b('start', 'Start now', 'pri'));
    if (st === 'paused_offload') acts.push(b('start', 'Start now'));
    if (failed.length || st === 'failed') acts.push(b('retry', 'Retry failed', 'pri'));
    if (['running', 'queued', 'paused', 'waiting_battery', 'paused_offload'].includes(st)) acts.push(b('cancel', 'Cancel', 'ghost'));
    const head = st === 'stopped' ? `Stopped, ${done} of ${total} done` : st === 'waiting_battery' ? `Waiting: battery below ${j.battery_floor || DITPower.state.floor}%` : st === 'paused_offload' ? 'Paused while a card offloads. It carries on by itself.' : st === 'done' ? `${done} of ${total} done and verified` : `${done} of ${total} clips`;
    const stats = [['fps', j.fps != null ? (+j.fps).toFixed(1) + ' fr/s' : ''], ['speed', j.speed != null ? (+j.speed).toFixed(1) + 'x real time' : ''], ['ETA', j.eta_s != null ? clock(j.eta_s) : ''], ['elapsed', j.elapsed_s != null ? clock(j.elapsed_s) : ''], ['output', j.bytes != null ? fbytes(j.bytes) : ''], ['drive free', j.dest_free != null ? fbytes(j.dest_free) : '']].filter((x) => x[1]);
    return `<article class="qj ${st}${o.dialog ? ' dlg' : ''}" data-qj="${j.id}">
      <div class="qh">${o.dialog ? '' : `<button type="button" class="grip qg" data-qgrip aria-label="Move ${esc(j.name || 'job')}: drag, or Up and Down keys"><i></i><i></i><i></i></button>`}<b class="qn">${esc(j.name || 'Proxy job')}</b>${chip}${j.preset ? `<span class="chip">${esc(j.preset)}</span>` : ''}<span class="grow"></span>${acts.join('')}</div>
      ${st === 'done' || st === 'cancelled' ? '' : bar(f, st === 'failed' ? 'warn' : st === 'running' ? '' : 'idle')}
      <div class="qs small"><b>${esc(head)}</b>${st === 'running' ? ` · ${pct(f)}%` : ''}</div>
      ${cur && st === 'running' ? `<div class="qcur"><span class="mono small">${esc(cur.name || '')}</span>${bar(cur.frac)}</div>` : ''}
      ${stats.length ? `<div class="qst">${stats.map(([k, v]) => `<span><small>${k}</small><b class="mono">${esc(v)}</b></span>`).join('')}</div>` : ''}
      ${failed.length ? `<div class="note bad qfail">${failed.slice(0, 3).map((c) => `<div><b>${esc(c.name || c.rel)}</b> ${reason(c)}</div>`).join('')}${failed.length > 3 ? `<div class="small">and ${failed.length - 3} more</div>` : ''}</div>` : ''}
      ${(j.clips || []).length ? `<details class="sec2" data-qdet="${j.id}" ${isOpen ? 'open' : ''}><summary>Each clip (${(j.clips || []).length})</summary><div class="qcl">${(j.clips || []).map(clipRow).join('')}</div></details>` : ''}</article>`;
  }
  function panelHtml() {
    const J = Q.jobs, run = J.filter((j) => j.state === 'running').length, any = J.some((j) => ['running', 'queued', 'waiting_battery'].includes(j.state)), ro = S.ro ? 'disabled' : '';
    const hold = Q.pausedAll ? '<div class="note qhold"><b>The queue is on hold.</b> Nothing starts until you press Resume all.</div>' : Q.offload && J.some((j) => j.state === 'queued' || j.state === 'paused_offload') ? '<div class="note qhold info"><b>Paused while a card offloads.</b> The offload has priority; the queue carries on by itself afterwards.</div>' : '';
    return `<h2 class="sec">Proxies and dailies</h2><div class="panel qpanel"><div class="row" style="margin-top:0"><button type="button" class="btn pri" data-px-open ${ro}>Make proxies / dailies</button>
      ${J.length ? `<span class="grow"></span>${Q.pausedAll ? `<button type="button" class="btn pri" data-qall="resume" ${ro}>Resume all</button>` : `<button type="button" class="btn" data-qall="pause" ${ro} ${any ? '' : 'disabled'}>Pause all</button>`}<button type="button" class="btn" data-qall="stop" ${ro} ${run || any ? '' : 'disabled'}>Stop all</button>` : ''}</div>
      ${hold}<div id="q-list">${J.length ? J.map((j) => jobHtml(j)).join('') : '<div class="muted small">No proxy jobs. Same names, same frame rate and timecode as the source: only size, codec, sound, LUT and burn-in change.</div>'}</div></div>`;
  }
  /* repaint only when something changed; open details and focus stay */
  function paint() {
    const host = document.getElementById('queue-host'); const sig = JSON.stringify([Q.jobs, Q.pausedAll, Q.offload, S.ro]);
    if (host && host.dataset.sig !== sig && !document.body.classList.contains('sorting') && !Q.drag) { host.dataset.sig = sig; const d = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.qgrip !== undefined ? document.activeElement.closest('[data-qj]') : null; host.innerHTML = panelHtml(); if (d) { const g = host.querySelector(`[data-qj="${d.dataset.qj}"] [data-qgrip]`); if (g) g.focus({ preventScroll: true }); } }
    document.querySelectorAll('[data-qdlg]').forEach((e) => { const j = Q.jobs.find((x) => String(x.id) === e.dataset.qdlg); if (j) { const h = jobHtml(j, { dialog: true, open: true }); if (e.dataset.sig !== h) { e.dataset.sig = h; e.innerHTML = h; } } });
    header();
  }
  function header() {
    const top = document.querySelector('.top'); if (!top) return; let w = document.getElementById('px-job'); const run = Q.jobs.filter((j) => j.state === 'running'), act = Q.jobs.filter((j) => ['running', 'queued', 'waiting_battery', 'paused_offload'].includes(j.state));
    if (!act.length && !Q.pausedAll) { if (w) w.hidden = true; return; }
    if (!w) { w = document.createElement('span'); w.id = 'px-job'; w.className = 'px-job'; top.insertBefore(w, document.getElementById('px-batt') || document.getElementById('stat')); }
    w.hidden = false; const tot = act.reduce((n, j) => n + (j.total || 0), 0), dn = act.reduce((n, j) => n + (j.done || 0), 0), f = tot ? dn / tot : 0, cur = run[0] && run[0].frac != null ? run[0].frac : f;
    w.innerHTML = `<button type="button" class="chip px-jb" id="px-jb" title="Proxy jobs. Opens the queue on the Offload page.">${Q.pausedAll ? 'Queue on hold' : run.length ? `Proxies ${dn}/${tot} · ${pct(cur)}%` : 'Proxies queued'}<span class="bar mini"><i style="width:${pct(f)}%"></i></span></button><button type="button" class="btn ghost px-sa" data-qall="${Q.pausedAll ? 'resume' : 'stop'}" ${S.ro ? 'disabled' : ''}>${Q.pausedAll ? 'Resume all' : 'Stop all'}</button>`;
  }
  const delay = () => { const run = Q.jobs.some((j) => j.state === 'running'), base = run ? 1500 : 15000; return base * (DITPower.on() ? 3 : 1) * (Q.jobs.length || run ? 1 : 1); };
  async function load(force) {
    if (!Q.known) return;      /* the server has not said it has proxy jobs (state.proxy_queue, a live frame, or a job started here): no request, so no 404 */
    if (!force && (document.hidden || Q.busy || Date.now() - Q.sse < 6000)) return; Q.busy = true;
    try { const j = await api('/queue'); apply(j); } catch (e) { /* the backend route is not there yet: the panel just stays idle */ }
    Q.busy = false;
  }
  function apply(j) { Q.jobs = (j.queue || j.jobs || []).slice(); Q.pausedAll = !!(j.paused_all || j.paused); Q.offload = !!(j.offload_active || j.offloading); Q.at = Date.now(); paint(); const d = delay(); if (d !== Q.d) { Q.d = d; loop(); } }
  function push(q) { Q.known = true; Q.sse = Date.now(); apply(q); }
  function loop() { clearTimeout(Q.timer); Q.timer = setTimeout(async () => { await load(); loop(); }, delay()); }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) { load(true); loop(); } else clearTimeout(Q.timer); });

  async function post(path, body) { try { const r = await api(path, body || {}); await load(true); return r; } catch (e) { toast(e.message, 5000); } }
  async function doAction(a, id) {
    const j = Q.jobs.find((x) => String(x.id) === String(id)), nm = (j && j.name) || 'job';
    if (a === 'top') { await post(`/queue/${id}/move`, { to: 'top' }); toast('Moved to the top', 1800); return; }
    if (a === 'pause') { await post(`/queue/${id}/pause`); toast('Paused ' + nm, 1800); return; }
    if (a === 'resume') { await post(`/queue/${id}/resume`); toast('Resumed ' + nm, 1800); return; }
    if (a === 'start') { await post(`/queue/${id}/start`); toast('Started now', 1800); return; }
    if (a === 'retry') { await post(`/queue/${id}/retry`); toast('Retrying the clips that failed', 2200); return; }
    if (a === 'stop') { const r = await post(`/queue/${id}/stop`); if (r) toast(`Stopped ${nm}. The finished clips are kept. Press Resume to carry on.`, 4500); return; }
    if (a === 'cancel') { const r = await post(`/queue/${id}/cancel`); if (r) undoMsg(`Cancelled ${nm}.`, async () => { await api(`/queue/${id}/retry`, {}); await load(); }, 'Back in the queue'); }
  }
  document.addEventListener('click', async (e) => {
    const t = e.target; if (!t.closest) return;
    const qa = t.closest('[data-qa]'); if (qa) { e.preventDefault(); return doAction(qa.dataset.qa, qa.dataset.id); }
    const all = t.closest('[data-qall]'); if (all) { const a = all.dataset.qall; await post(`/queue/all/${a}`); toast({ pause: 'Queue paused', resume: 'Queue resumed', stop: 'Everything stopped. The finished clips are kept. Press Resume all to carry on.' }[a], 3500); return; }
    if (t.closest('#px-jb')) { if (S.view !== 'offload') await show('offload'); const h = document.getElementById('queue-host'); if (h) h.scrollIntoView({ block: 'start' }); return; }
    if (t.closest('[data-px-open]')) { DITProxies.open({}); }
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
  if (typeof VIEWS !== 'undefined') { const o0 = VIEWS.offload; VIEWS.offload = async () => { await o0(); mount(); }; }
  loop(); setTimeout(() => load(true), 600);
  return { push, jobs: () => Q.jobs, jobHtml, state: Q, load, apply };
})();

/* ---------------------------------------------------------------------------------------------------------------- the dialog */
const DITProxies = (() => {
  const BUILTIN = [
    { id: 'edit', name: 'Edit proxies', hint: 'ProRes Proxy, 1920 wide, camera sound, no LUT, no burn-in. Relinks in your editor.', res: '1920', codec: 'prores_proxy', audio: 'camera', lut: { on: false, mode: 'auto' }, tcfile: 'source', lockTc: true, burn: 'off', wm: { on: false } },
    { id: 'avid', name: 'Avid proxies', hint: 'DNxHR LB, 1920 wide, camera sound, no LUT, no burn-in. Relinks in Avid.', res: '1920', codec: 'dnxhr_lb', audio: 'camera', lut: { on: false, mode: 'auto' }, tcfile: 'source', lockTc: true, burn: 'off', wm: { on: false } },
    { id: 'dailies', name: 'Review dailies', hint: 'H.264, 1920 wide, camera and recorder sound, LUT on, timecode and clip name burned in.', res: '1920', codec: 'h264', audio: 'both', lut: { on: true, mode: 'auto' }, tcfile: 'source', lockTc: false, burn: 'source', wm: { on: true } },
  ];
  const CODECS = [['h264', 'H.264 (small, plays anywhere)'], ['h265', 'H.265'], ['prores_proxy', 'ProRes Proxy'], ['prores_lt', 'ProRes LT'], ['dnxhr_lb', 'DNxHR LB'], ['dnxhr_sq', 'DNxHR SQ']];
  const RES = [['source', 'Same as the source'], ['3840', '3840 wide'], ['1920', '1920 wide'], ['1280', '1280 wide'], ['960', '960 wide']];
  const ls = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const ITEMS0 = () => [
    { id: 'tc', label: 'Timecode', on: true, x: 3, y: 90, size: 4.2, op: 100, color: '#FFFFFF', bg: 'box', bgc: '#000000', bgop: 60, pad: 6, outline: false },
    { id: 'name', label: 'Clip name', on: true, x: 3, y: 4, size: 3.4, op: 100, color: '#FFFFFF', bg: 'box', bgc: '#000000', bgop: 60, pad: 6, outline: false },
    { id: 'scene', label: 'Scene / take', on: false, x: 70, y: 4, size: 3.4, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: 6, outline: true },
    { id: 'camera', label: 'Camera', on: false, x: 70, y: 90, size: 3.4, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: 6, outline: true },
    { id: 'date', label: 'Date', on: false, x: 40, y: 4, size: 3.4, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: 6, outline: true },
    { id: 'custom', label: 'Custom text', on: false, x: 40, y: 47, size: 5, op: 100, color: '#FFFFFF', bg: 'none', bgc: '#000000', bgop: 60, pad: 6, outline: true, text: 'FOR REVIEW' },
  ];
  const SPOTS = [['tl', 'Top left', 3, 4], ['tc', 'Top centre', 38, 4], ['tr', 'Top right', 72, 4], ['bl', 'Bottom left', 3, 90], ['bc', 'Bottom centre', 38, 90], ['br', 'Bottom right', 72, 90]];
  const full = (p) => { const m = ls('dit-px-opt-' + p.id, null); const o = Object.assign({ res: '1920', codec: 'h264', audio: 'camera', tcfile: 'source', tcstart: '00:00:00:00', burn: 'off', dest: 'auto', link: false, items: ITEMS0() }, JSON.parse(JSON.stringify(p)), m || {}); o.lut = Object.assign({ on: false, mode: 'auto', show: '' }, p.lut, (m || {}).lut); o.wm = Object.assign({ on: false }, p.wm, (m || {}).wm); o.lockTc = p.lockTc; o.id = p.id; o.name = p.name; o.hint = p.hint; if (p.lockTc) o.tcfile = 'source'; o.items = (o.items && o.items.length ? o.items : ITEMS0()); return o; };
  let D = null;

  function targets(sel) {
    if (sel.clips && sel.clips.length) return { clips: sel.clips, label: sel.clips.length === 1 ? DITSlate.cname(sel.clips[0]) : sel.clips.length + ' clips' };
    if (sel.roll != null) { const cl = ((window.DITSlate && DITSlate.L.clips) || []).filter((c) => c.job_id === +sel.roll && c.kind !== 'sound'); return { roll: +sel.roll, clips: cl, label: sel.label || ('card of job ' + sel.roll) }; }
    const chosen = window.DITSlate ? [...DITSlate.L.sel].map(DITSlate.find).filter((c) => c && c.kind !== 'sound') : [];
    const all = window.DITSlate ? DITSlate.L.clips.filter((c) => c.kind !== 'sound') : [];
    return chosen.length ? { clips: chosen, label: chosen.length + ' selected clip' + (chosen.length > 1 ? 's' : '') } : { clips: all, label: 'all ' + all.length + ' clips', all: true };
  }
  const tcOf = (c) => c.tc || '00:00:00:00';
  const itemText = (it, c, o) => {
    const u = (f) => ((c.user || {})[f] || {}).v || '';
    if (it.id === 'tc') return o.burn === 'frames' ? '000000' : o.burn === 'file' ? (o.tcfile === 'zero' ? '00:00:00:00' : o.tcfile === 'custom' ? (o.tcstart || '00:00:00:00') : tcOf(c)) : tcOf(c);
    if (it.id === 'name') return c.name || String(c.rel || '').split('/').pop();
    if (it.id === 'scene') return [u('scene') && 'Sc ' + u('scene'), u('take') && 'Tk ' + u('take')].filter(Boolean).join('  ') || 'Sc 12A  Tk 3';
    if (it.id === 'camera') return c.camera || 'Cam A';
    if (it.id === 'date') return new Date().toISOString().slice(0, 10);
    return it.text || '';
  };
  const hex2 = (h, a) => { const m = /^#?([0-9a-f]{6})$/i.exec(h || ''); if (!m) return `rgba(0,0,0,${a})`; const n = parseInt(m[1], 16); return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`; };

  function itemStyle(it, fh) {
    const px = it.size / 100 * fh, bg = it.bg === 'none' ? 'transparent' : hex2(it.bgc, it.bgop / 100), pad = it.pad / 10 * px * .6;
    const base = `left:${it.x}%;top:${it.y}%;font-size:${px.toFixed(1)}px;color:${hex2(it.color, it.op / 100)};background:${bg};padding:${pad.toFixed(1)}px ${(pad * 1.4).toFixed(1)}px;`;
    return base + (it.bg === 'bar' ? 'left:0;right:0;width:100%;box-sizing:border-box;' : '') + (it.outline ? 'text-shadow:0 0 2px #000,0 0 2px #000,1px 1px 2px #000;' : '');
  }
  function colorBtn(k, id, val, label) { return `<button type="button" class="px-cb" data-pxc="${k}" data-pxi="${id}" aria-label="${label} colour ${esc(val)}" title="${label}: ${esc(val)}"><i style="background:${esc(val)}"></i></button>`; }
  function itemsHtml(o) {
    return o.items.map((it) => `<div class="px-ir" data-ir="${it.id}"><label class="chk"><input type="checkbox" data-pxit="${it.id}:on" ${it.on ? 'checked' : ''}> <b>${it.label}</b></label>
      ${it.id === 'tc' ? `<label class="f">Burned-in<select data-pxo="burn"><option value="off" ${o.burn === 'off' ? 'selected' : ''}>Off</option><option value="source" ${o.burn === 'source' ? 'selected' : ''}>Source TC</option><option value="file" ${o.burn === 'file' ? 'selected' : ''}>File TC</option><option value="frames" ${o.burn === 'frames' ? 'selected' : ''}>Frame count</option></select></label>` : ''}
      ${it.id === 'custom' ? `<label class="f">Text<input data-pxit="${it.id}:text" value="${esc(it.text || '')}" size="14" maxlength="60"></label>` : ''}
      <div class="px-num"><label class="f">X %<input type="number" step="0.5" min="0" max="100" value="${(+it.x).toFixed(1)}" data-pxit="${it.id}:x"></label><label class="f">Y %<input type="number" step="0.5" min="0" max="100" value="${(+it.y).toFixed(1)}" data-pxit="${it.id}:y"></label><label class="f">Size<input type="number" step="0.2" min="1" max="20" value="${(+it.size).toFixed(1)}" data-pxit="${it.id}:size"></label>
        <label class="f">Background<select data-pxit="${it.id}:bg"><option value="none" ${it.bg === 'none' ? 'selected' : ''}>None</option><option value="box" ${it.bg === 'box' ? 'selected' : ''}>Box</option><option value="bar" ${it.bg === 'bar' ? 'selected' : ''}>Full-width bar</option></select></label></div>
      <div class="px-num"><span class="f">Text ${colorBtn('color', it.id, it.color, 'Text')}</span><span class="f">Background ${colorBtn('bgc', it.id, it.bgc, 'Background')}</span><label class="f">Padding<input type="number" min="0" max="30" value="${it.pad}" data-pxit="${it.id}:pad"></label><label class="chk"><input type="checkbox" data-pxit="${it.id}:outline" ${it.outline ? 'checked' : ''}> Outline</label></div>
      <label class="pl-sl"><span>Opacity</span><input type="range" min="0" max="100" value="${it.op}" data-pxit="${it.id}:op" aria-label="${it.label} opacity"><output>${it.op}%</output></label>
      <label class="pl-sl"><span>Background opacity</span><input type="range" min="0" max="100" value="${it.bgop}" data-pxit="${it.id}:bgop" aria-label="${it.label} background opacity"><output>${it.bgop}%</output></label></div>`).join('');
  }
  function formHtml(o, T) {
    const tile = (p) => `<button type="button" class="pcard px-tile" data-pxp="${esc(p.id)}" aria-pressed="${o.id === p.id}"><b>${esc(p.name)}</b><span class="ex">${esc(p.hint || 'Saved preset')}</span></button>`;
    const lut = o.lut, lk = o.lockTc;
    return `<p class="nle-lead"><b>Same names, same frame rate and timecode as the source.</b> Only the picture size, codec, sound, LUT and what is burned in change.</p>
      <div class="pcards px-tiles">${D.presets.map(tile).join('')}</div>
      <div class="px-tgt small muted">For <b>${esc(T.label)}</b>${T.all ? ' (nothing is ticked on the Clips page)' : ''}${T.clips.length ? '' : ' - no clips found'}</div>
      <fieldset><legend>Options</legend><div class="row">
        <label class="f">Resolution<select data-pxo="res">${RES.map(([v, l]) => `<option value="${v}" ${o.res === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="f">Codec<select data-pxo="codec">${CODECS.map(([v, l]) => `<option value="${v}" ${o.codec === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <div class="f"><span>Sound</span><span class="seg" role="radiogroup" aria-label="Sound">${[['camera', 'Camera'], ['recorder', 'Recorder'], ['both', 'Both']].map(([v, l]) => `<label><input type="radio" name="px-au" value="${v}" data-pxo="audio" ${o.audio === v ? 'checked' : ''}><span>${l}</span></label>`).join('')}</span></div>
        <label class="f">Destination<select data-pxo="dest"><option value="auto" ${o.dest === 'auto' ? 'selected' : ''}>Automatic: proxy folder on the backup drive</option>${((S.st && S.st.cards) || []).filter((c) => c.type === 'drive').map((c) => `<option value="${esc(c.name)}" ${o.dest === c.name ? 'selected' : ''}>${esc(c.name)}${c.attached ? '' : ' (not attached)'}</option>`).join('')}</select></label></div></fieldset>
      <fieldset><legend>LUT</legend><div class="row"><button type="button" class="btn" data-pxlut aria-pressed="${lut.on}">${lut.on ? 'LUT on' : 'No LUT'}</button>
        <span class="small muted">${lut.on ? 'The picture is baked with the LUT.' : 'The picture stays as recorded (log / flat).'}</span>
        ${lut.on ? `<label class="f">LUT<select data-pxlm><option value="auto" ${lut.mode === 'auto' ? 'selected' : ''}>Auto by camera (the viewing LUT for each clip's log)</option>${D.luts.map((l) => `<option value="show:${esc(l.id || l.name)}" ${lut.mode === 'show' && lut.show === (l.id || l.name) ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}<option value="upload" ${lut.mode === 'upload' ? 'selected' : ''}>Upload .cube</option></select></label>${lut.mode === 'upload' ? `<label class="f">.cube file<input type="file" accept=".cube" data-pxup></label><span class="small muted">${esc(lut.upname || 'none chosen')}</span>` : ''}` : ''}</div></fieldset>
      <div class="px-two"><fieldset><legend>Timecode in file</legend><div class="seg" role="radiogroup" aria-label="Timecode in file">${[['source', 'Source'], ['zero', 'Start at 00:00:00:00'], ['custom', 'Custom start']].map(([v, l]) => `<label><input type="radio" name="px-tf" value="${v}" data-pxo="tcfile" ${o.tcfile === v ? 'checked' : ''} ${lk && v !== 'source' ? 'disabled' : ''}><span>${l}</span></label>`).join('')}</div>${o.tcfile === 'custom' ? `<label class="f">Start<input data-pxo="tcstart" value="${esc(o.tcstart)}" size="12" placeholder="01:00:00:00"></label>` : ''}<div class="small muted">for relinking in your editor${lk ? '. Edit and Avid proxies keep the source timecode so they relink to the originals.' : ''}</div></fieldset>
      <fieldset><legend>Burned-in timecode</legend><div class="seg" role="radiogroup" aria-label="Burned-in timecode">${[['off', 'Off'], ['source', 'Source TC'], ['file', 'File TC'], ['frames', 'Frame count']].map(([v, l]) => `<label><input type="radio" name="px-bn" value="${v}" data-pxo="burn" ${o.burn === v ? 'checked' : ''}><span>${l}</span></label>`).join('')}</div><div class="small muted">visible on the picture. Position, size and opacity are the Timecode item below.</div></fieldset></div>
      <fieldset><legend>Watermark and burn-in</legend><div class="row"><button type="button" class="btn" data-pxwm aria-pressed="${o.wm.on}">${o.wm.on ? 'Watermark on' : 'Watermark off'}</button><label class="chk"><input type="checkbox" data-pxlink ${o.link ? 'checked' : ''}> Link timecode and clip name (they move together)</label>
        <span class="small muted">Quick place:</span><span class="px-spots" role="group" aria-label="Quick place for the selected item">${SPOTS.map(([k, l]) => `<button type="button" class="btn" data-pxspot="${k}" title="${l}" aria-label="${l}"><i class="sp ${k}"></i></button>`).join('')}</span></div>
        <div class="px-pv" id="px-pv"><div class="px-pvc"><b class="small muted">Before</b><div class="px-fr" id="px-before"><img alt="First frame before"></div></div><div class="px-pvc"><b class="small muted">After</b><div class="px-fr" id="px-after"><canvas></canvas><img alt="First frame after" class="px-raw"><div class="px-ov" id="px-ov"></div></div></div></div>
        <div class="small muted" id="px-pvn"></div><div class="px-items" id="px-items">${itemsHtml(o)}</div></fieldset>
      <div class="px-est small" id="px-est" aria-live="polite"></div>`;
  }
  async function open(sel) {
    const T = targets(sel || {}); let pres = []; let luts = [];
    try { const j = await api('/proxy-presets'); pres = (j.presets || []).filter((p) => !BUILTIN.some((b) => b.id === p.id)); } catch (e) {}
    try { const j = await api('/luts'); luts = (Array.isArray(j) ? j : j.luts || []).filter((l) => l && l.name); } catch (e) {}
    const lastId = ls('dit-px-last', 'dailies'); const all = BUILTIN.concat(pres); const start = all.find((p) => p.id === lastId) || BUILTIN[2];
    D = { T, presets: all, luts, o: full(start), dlg: null, img: null, selItem: 'tc', gl: null, lutTex: null };
    const dlg = KIT.dialog({ title: 'Make proxies / dailies', wide: true, html: '<div id="px-root"></div>', onclose: () => { D = null; } }); D.dlg = dlg;
    const root = $('#px-root', dlg.el); D.root = root; paint(); root.addEventListener('click', onClick); root.addEventListener('input', onInput); root.addEventListener('change', onInput); root.addEventListener('pointerdown', onPointer); root.addEventListener('keydown', onKey);
    first(T.clips[0]);
  }
  function foot() {
    const j = D.job; if (j) return `<div id="px-prog" data-qdlg="${j.id}"></div><div class="dlg-foot"><span class="why"></span><button type="button" class="btn" data-dlg-x2>Close</button></div>`;
    return `<div class="dlg-foot"><span class="why" id="px-why"></span><button type="button" class="btn" data-dlg-x2>Close</button><button type="button" class="btn" data-pxgo="queue" ${S.ro || !D.T.clips.length ? 'disabled' : ''}>Add to queue</button><button type="button" class="btn pri" data-pxgo="now" ${S.ro || !D.T.clips.length ? 'disabled' : ''}>Start now</button><button type="button" class="btn ghost" data-pxsave>Save as preset</button></div>`;
  }
  function paint(keep) {
    const root = D.root; if (!root) return; const f = document.activeElement, id = f && f.closest && f.closest('[data-ir]') ? null : null;
    if (D.job) { root.innerHTML = `<p class="nle-lead">Job started. It is also in the queue on the Offload page and in the header.</p>${foot()}`; const e = $('#px-prog', root); const jj = DITQueue.jobs().find((x) => String(x.id) === String(D.job.id)) || D.job; e.innerHTML = DITQueue.jobHtml(jj, { dialog: true, open: true }); e.dataset.qdlg = D.job.id; return; }
    const y = D.dlg.el.scrollTop; root.innerHTML = formHtml(D.o, D.T) + foot(); D.dlg.el.scrollTop = y; draw(); estimate();
  }
  async function first(c) {
    if (!c || !D) return; D.first = c;
    try { const j = await api(`/clips/${c.job_id}~${encodeURIComponent(c.rel)}/play`); D.view_lut = j.view_lut; D.curve = j.camera_log; } catch (e) {}
    const src = `/api/clips/${c.job_id}~${encodeURIComponent(c.rel)}/frame?f=0&w=640`; D.img = new Image(); D.img.crossOrigin = 'anonymous';
    D.img.onload = () => { if (D) draw(); }; D.img.onerror = () => { if (D) { D.img = null; draw(); } }; D.img.src = src; draw();
  }
  /* before / after: the first frame as it is, and with the LUT and the burn-in (the LUT on the GPU, the burn-in as overlay items in % of the frame) */
  async function lutFor() {
    const o = D.o; if (!o.lut.on || o.lut.mode === 'upload') return o.lut.up ? DITGL.parseCube(o.lut.up) : null;
    const id = o.lut.mode === 'show' ? o.lut.show : (typeof D.view_lut === 'object' && D.view_lut ? D.view_lut.id : D.view_lut); const it = D.luts.find((l) => l.id === id || l.name === id); if (!it) return null;
    const key = it.id || it.name; if (D.lutKey === key) return D.lutParsed; try { const t = await (await fetch(it.url || it.src || '/api/luts/' + key + '.cube')).text(); D.lutKey = key; D.lutParsed = DITGL.parseCube(t); } catch (e) { D.lutParsed = null; } return D.lutParsed;
  }
  async function draw() {
    if (!D || !D.root) return; const bf = $('#px-before img', D.root), af = $('#px-after', D.root); if (!af) return;
    if (D.img && D.img.complete && D.img.naturalWidth) { bf.src = D.img.src; $('.px-raw', af).src = D.img.src; }
    const cv = $('canvas', af), raw = $('.px-raw', af), note = $('#px-pvn', D.root); const lp = await lutFor(); if (!D || !D.root) return;
    let gl = D.gl; if (!gl || D.glc !== cv) { try { cv.width = 640; cv.height = 360; gl = D.gl = DITGL.create(cv); D.glc = cv; } catch (e) { gl = D.gl = null; } }
    if (lp && gl && D.img && D.img.complete && D.img.naturalWidth) { gl.setLut(lp); gl.draw(D.img, { lut: true, mode: 'none', curve: 0 }); cv.hidden = false; raw.hidden = true; note.textContent = 'The preview shows the LUT and the burn-in as they will look.'; }
    else { cv.hidden = true; raw.hidden = false; note.textContent = D.o.lut.on ? (gl ? 'The LUT for this clip could not be found, so the preview shows no LUT.' : 'The LUT preview needs WebGL2; the file is still made with the LUT.') : (D.img ? 'No LUT: the picture stays as recorded.' : 'No frame yet from the server for the preview.'); }
    overlay();
  }
  function overlay() {
    const af = $('#px-after', D.root), ov = $('#px-ov', af), fh = af.clientHeight || 270, c = D.first || {}, o = D.o, n = [];
    ov.innerHTML = o.items.filter((it) => it.on && !(it.id === 'tc' && o.burn === 'off') && (o.wm.on || it.id === 'tc')).map((it) => `<div class="px-it${D.selItem === it.id ? ' sel' : ''}" tabindex="0" data-it="${it.id}" style="${itemStyle(it, fh)}" role="button" aria-label="${it.label}: drag, or arrow keys to move">${esc(itemText(it, c, o))}${D.selItem === it.id ? '<i class="px-rs" data-rs aria-hidden="true"></i>' : ''}</div>`).join('') + '<i class="px-snap v" hidden></i><i class="px-snap h" hidden></i>';
  }
  function estimate() {
    const e = $('#px-est', D.root); if (!e) return; const b = S.st && S.st.battery, n = D.T.clips.length;
    const bat = b && !b.charging ? ` Estimated battery cost: ${n && b.cost_pct_per_clip ? '~' + Math.max(1, Math.round(n * b.cost_pct_per_clip)) + '%' : 'shown once the server has measured a job'}. Power saver mode ${DITPower.on() ? 'is on' : 'is off'}.` : '';
    e.textContent = `${n} clip${n === 1 ? '' : 's'} will be made.${bat}`;
  }
  const setIt = (id, k, v) => { const it = D.o.items.find((x) => x.id === id); if (!it) return; it[k] = v; };
  function remember() { lsSet('dit-px-opt-' + D.o.id, { res: D.o.res, codec: D.o.codec, audio: D.o.audio, tcfile: D.o.tcfile, tcstart: D.o.tcstart, burn: D.o.burn, dest: D.o.dest, link: D.o.link, lut: D.o.lut, wm: D.o.wm, items: D.o.items }); lsSet('dit-px-last', D.o.id); }
  function onClick(e) {
    const b = e.target.closest('button'); if (!b) return; const o = D.o;
    if (b.dataset.pxp) { const p = D.presets.find((x) => x.id === b.dataset.pxp); D.o = full(p); lsSet('dit-px-last', p.id); return paint(); }
    if (b.dataset.pxlut !== undefined) { o.lut.on = !o.lut.on; remember(); return paint(); }
    if (b.dataset.pxwm !== undefined) { o.wm.on = !o.wm.on; remember(); return paint(); }
    if (b.dataset.pxspot) { const sp = SPOTS.find((s) => s[0] === b.dataset.pxspot), it = o.items.find((x) => x.id === D.selItem); if (it) { moveTo(it, sp[2], sp[3]); remember(); paint(); } return; }
    if (b.dataset.pxc) { return colorPop(b); }
    if (b.dataset.pxgo) return go(b.dataset.pxgo === 'queue');
    if (b.dataset.pxsave !== undefined) return savePreset();
    if (b.dataset.dlgX2 !== undefined) D.dlg.close();
  }
  function moveTo(it, x, y) { const dx = x - it.x, dy = y - it.y; it.x = clamp(x, 0, 100); it.y = clamp(y, 0, 100); if (D.o.link && ['tc', 'name'].includes(it.id)) { const m = D.o.items.find((q) => q.id === (it.id === 'tc' ? 'name' : 'tc')); if (m) { m.x = clamp(m.x + dx, 0, 100); m.y = clamp(m.y + dy, 0, 100); } } }
  function onInput(e) {
    const t = e.target, o = D.o; if (!t.dataset) return;
    if (t.dataset.pxo !== undefined) { if (e.type !== 'change' && t.tagName !== 'INPUT') return; if (t.type === 'radio' && !t.checked) return; o[t.dataset.pxo] = t.value; remember(); return (e.type === 'change' ? paint() : null); }
    if (t.dataset.pxit) { const [id, k] = t.dataset.pxit.split(':'); let v = t.type === 'checkbox' ? t.checked : t.type === 'number' || t.type === 'range' ? +t.value : t.value; if (t.type === 'range') { const out = t.parentNode.querySelector('output'); if (out) out.textContent = v + '%'; }
      if (t.type === 'number' && k === 'x') { const it = o.items.find((q) => q.id === id); moveTo(it, v, it.y); } else if (t.type === 'number' && k === 'y') { const it = o.items.find((q) => q.id === id); moveTo(it, it.x, v); } else setIt(id, k, v);
      D.selItem = id; remember(); if (e.type === 'change' && (t.type === 'checkbox' || t.tagName === 'SELECT')) return paint(); return overlay(); }
    if (t.dataset.pxlm !== undefined && e.type === 'change') { const v = t.value; if (v === 'auto' || v === 'upload') { o.lut.mode = v; } else { o.lut.mode = 'show'; o.lut.show = v.slice(5); } remember(); return paint(); }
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
    const snapV = $('.px-snap.v', D.root), snapH = $('.px-snap.h', D.root);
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
  /* in-app colour picker: swatches (black, white, the app accent), the last colours used, a hex field and three square sliders */
  function colorPop(btn) {
    const old = document.querySelector('.px-cp'); if (old) old.remove(); const o = D.o, it = o.items.find((x) => x.id === btn.dataset.pxi), key = btn.dataset.pxc; let cur = it[key];
    const acc = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#35D0FF', rec = ls('dit-px-recent', []), sw = ['#000000', '#FFFFFF', acc.length === 7 ? acc.toUpperCase() : '#35D0FF'].concat(rec.filter((c) => !['#000000', '#FFFFFF'].includes(c))).slice(0, 10);
    const el = document.createElement('div'); el.className = 'px-cp'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', 'Colour');
    const rgb = (h) => { const n = parseInt(h.slice(1), 16); return [n >> 16, (n >> 8) & 255, n & 255]; }, hx = (r, g, b) => '#' + [r, g, b].map((v) => clamp(Math.round(v), 0, 255).toString(16).padStart(2, '0')).join('').toUpperCase();
    const put = (h) => { cur = h; it[key] = h; el.querySelector('.hex').value = h; const [r, g, b] = rgb(h); ['r', 'g', 'b'].forEach((c, i) => { el.querySelector('.' + c).value = [r, g, b][i]; }); btn.querySelector('i').style.background = h; overlay(); };
    el.innerHTML = `<div class="px-sw">${sw.map((c) => `<button type="button" class="px-s" data-c="${c}" aria-label="${c}" style="background:${c}"></button>`).join('')}</div><label class="f">Hex<input class="hex" value="${cur}" size="8" maxlength="7" autocomplete="off"></label>${['r', 'g', 'b'].map((c, i) => `<label class="pl-sl"><span>${c.toUpperCase()}</span><input type="range" class="${c}" min="0" max="255" value="${rgb(/^#[0-9a-f]{6}$/i.test(cur) ? cur : '#000000')[i]}"><output></output></label>`).join('')}<button type="button" class="btn pri" data-done>Done</button>`;
    D.dlg.el.appendChild(el); const rc = btn.getBoundingClientRect(), dr = D.dlg.el.getBoundingClientRect(); el.style.left = Math.max(8, Math.min(dr.width - 250, rc.left - dr.left)) + 'px'; el.style.top = Math.max(8, rc.bottom - dr.top + 4 + D.dlg.el.scrollTop) + 'px';
    const fin = () => { const r2 = ls('dit-px-recent', []).filter((c) => c !== cur); r2.unshift(cur); lsSet('dit-px-recent', r2.slice(0, 8)); remember(); el.remove(); document.removeEventListener('mousedown', off, true); btn.focus(); };
    const off = (ev) => { if (!el.contains(ev.target) && ev.target !== btn && !btn.contains(ev.target)) fin(); };
    el.addEventListener('click', (ev) => { const s = ev.target.closest('[data-c]'); if (s) put(s.dataset.c); if (ev.target.closest('[data-done]')) fin(); });
    el.addEventListener('input', (ev) => { const t = ev.target; if (t.classList.contains('hex')) { if (/^#[0-9a-f]{6}$/i.test(t.value)) { cur = t.value.toUpperCase(); it[key] = cur; btn.querySelector('i').style.background = cur; overlay(); } } else if (t.type === 'range') { put(hx(+el.querySelector('.r').value, +el.querySelector('.g').value, +el.querySelector('.b').value)); } });
    el.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') { ev.stopPropagation(); fin(); } }, true); setTimeout(() => document.addEventListener('mousedown', off, true), 0); el.querySelector('.hex').focus();
  }
  async function go(queue) {
    const o = D.o, T = D.T, why = $('#px-why', D.root); why.textContent = '';
    try {
      const body = { clip_ids: T.roll != null ? undefined : T.clips.map((c) => `${c.job_id}~${encodeURIComponent(c.rel)}`), roll: T.roll, preset_id: o.id, preset: { name: o.name, res: o.res, codec: o.codec, audio: o.audio, lut: { on: o.lut.on, mode: o.lut.mode, show: o.lut.show, cube: o.lut.mode === 'upload' ? o.lut.up : undefined }, tc_file: o.tcfile, tc_start: o.tcfile === 'custom' ? o.tcstart : undefined, burn: o.burn, watermark: o.wm.on ? { link: o.link, items: o.items.filter((it) => it.on).map((it) => ({ id: it.id, x: it.x, y: it.y, size: it.size, opacity: it.op, color: it.color, bg: it.bg, bg_color: it.bgc, bg_opacity: it.bgop, padding: it.pad, outline: it.outline, text: it.text })) } : null, dest: o.dest }, queue };
      const r = await api('/proxies', body); remember(); D.job = r.job || { id: r.job_id || r.id }; DITQueue.state.known = true; await DITQueue.load(true); paint(); toast(queue ? 'Added to the queue' : 'Started', 2200);
    } catch (e) { why.textContent = e.message; }
  }
  async function savePreset() {
    const o = D.o, nm = (prompt0() || '').trim(); if (!nm) return; const p = { id: 'custom-' + nm.toLowerCase().replace(/[^a-z0-9]+/g, '-'), name: nm, hint: 'Saved preset', res: o.res, codec: o.codec, audio: o.audio, lut: o.lut, tcfile: o.tcfile, burn: o.burn, wm: o.wm, items: o.items };
    try { await api('/proxy-presets', { preset: p }); lsSet('dit-px-opt-' + p.id, p); D.presets.push(p); D.o = full(p); lsSet('dit-px-last', p.id); paint(); toast('Preset saved: ' + nm, 2200); } catch (e) { $('#px-why', D.root).textContent = e.message; }
  }
  /* no window.prompt: a small in-dialog name field */
  function prompt0() { const e = $('#px-why', D.root); if (!D.nameAsk) { D.nameAsk = true; e.innerHTML = `<input id="px-nm" placeholder="Preset name" size="16" maxlength="40" autocomplete="off"> <button type="button" class="btn" data-pxsave2>Save</button>`; $('#px-nm', D.root).focus(); return ''; } D.nameAsk = false; return ($('#px-nm', D.root) || {}).value; }
  document.addEventListener('click', (e) => {
    const t = e.target; if (!t.closest) return;
    const s2 = t.closest('[data-pxsave2]'); if (s2 && D) { savePreset(); return; }
    const mk = t.closest('[data-a="mkproxy"]'); if (mk) { e.stopPropagation(); e.preventDefault(); open({ roll: +mk.dataset.id, label: 'this card' }); return; }
    const bp = t.closest('[data-bproxy]'); if (bp) { e.stopPropagation(); e.preventDefault(); open({}); return; }
  }, true);
  return { open };
})();

/* Settings (More, System): "Make dailies after offload" with a preset picker (off by default), "Power saver mode" with its floor slider inside the details */
(() => {
  if (typeof VIEWS === 'undefined') return; const s0 = VIEWS.system;
  VIEWS.system = async () => {
    await s0(); const m = $('#main'); let pres = [{ id: 'dailies', name: 'Review dailies' }, { id: 'edit', name: 'Edit proxies' }, { id: 'avid', name: 'Avid proxies' }];
    if (DITQueue.state.known) { try { const j = await api('/proxy-presets'); (j.presets || []).forEach((p) => { if (!pres.some((x) => x.id === p.id)) pres.push(p); }); } catch (e) {} }
    const sv = DITPower.sv, listed = (k) => !!(S.st && S.st.settings && k in S.st.settings), keep = (k) => (listed(k) ? '' : ' <span class="muted small">(kept in this browser until the server lists it)</span>');
    const h = document.createElement('div'); h.id = 'px-set-host'; const ro = S.ro ? 'disabled' : '';
    h.innerHTML = `<h2 class="sec">Proxies, dailies and power</h2><div class="panel px-set">
      <label class="chk"><input type="checkbox" data-pxs="dailies_after_offload" ${sv('dailies_after_offload', false) ? 'checked' : ''} ${ro}> <b>Make dailies after offload</b></label>${keep('dailies_after_offload')}
      <div class="row"><label class="f">Preset<select data-pxs="dailies_preset" ${ro}>${pres.map((p) => `<option value="${esc(p.id)}" ${sv('dailies_preset', 'dailies') === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select></label></div>
      <div class="muted small">Off by default. When it is on, every finished offload queues one job with this preset. Same names, same frame rate and timecode as the source.</div>
      <hr class="px-hr"><label class="chk"><input type="checkbox" data-pxs="power_saver" ${sv('power_saver', false) ? 'checked' : ''} ${ro}> <b>Power saver mode</b></label>${keep('power_saver')}
      <div class="muted small">Lighter screen: no moving zebra stripes, slower refresh when nothing is happening, heavy proxy jobs wait below the battery floor. It also switches itself on while the Mac is unplugged or macOS Low Power Mode is on${DITPower.on() ? ' (on now: ' + esc(DITPower.why()) + ')' : ''}.</div>
      <label class="chk"><input type="checkbox" data-pxs="power_saver_auto" ${sv('power_saver_auto', true) !== false ? 'checked' : ''} ${ro}> Switch on by itself when unplugged or in Low Power Mode</label>
      <details class="sec2"><summary>Battery floor</summary><label class="pl-sl"><span>Heavy jobs wait while the battery is below</span><input type="range" min="10" max="60" step="5" value="${sv('battery_floor', 30)}" data-pxs="battery_floor" aria-label="Battery floor in percent" ${ro}><output>${sv('battery_floor', 30)}%</output></label></details></div>`;
    m.appendChild(h);
    h.addEventListener('change', (e) => { const t = e.target, k = t.dataset && t.dataset.pxs; if (!k) return; const v = t.type === 'checkbox' ? t.checked : t.type === 'range' ? +t.value : t.value; setSetting(k, v); if (k === 'battery_floor') DITPower.state.floor = v; toast('Saved', 1200); });
    h.addEventListener('input', (e) => { const t = e.target; if (t.type === 'range') { const o = t.parentNode.querySelector('output'); if (o) o.textContent = t.value + '%'; } });
  };
})();
