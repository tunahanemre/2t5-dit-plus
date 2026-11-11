'use strict';
/* OBJECT FINDER (find objects in clips; spec 2026-11-10 v5, wave 4). Classic script, loaded after clips2.js, slate.js and player.js (index.html).
   Requirement: Locate starts with one click in the app, no terminal commands.
   - ONE "Find objects" control: Clips toolbar (the active project), Setup -> Project (that project), each clip card, the selection bar and drawer, the clip Details and the player.
     It starts at once with the current settings: no dialog. When the model or its Python is missing on this Mac the same click sets them up (progress in place) and then starts.
     While it works the control reads "Analyzing · 12% · ~3 h left" with Pause and Stop; a wait names its reason and offers the step that gets past it.
   - Cards: a fixed-height objects row (chips, coverage, state, one small button); the row is on EVERY card, so all cards stay the same height and nothing moves when results arrive.
   - Find: "Find in the picture" turns plain words into the object filter (aliases: "red car" finds car; colors are not indexed); "object:car" also works in the search box.
   - Settings -> Objects: labels, frame interval, near-duplicate skip, the live estimate, the per-project override, Re-analyze with new settings, the schedule with its hours editor,
     the model and Python (set up from here), memory, summary; Show details (what it did and why it waits) and Check this Mac.
   - Player: Objects toggles the boxes of the nearest analyzed frame (on demand), plus Find objects for the clip.
   Never a native dialog, never a "run this command" line; every refusal carries its fix or a "do it anyway" button. Uses $, $$, esc, api, toast, askMsg, KIT, S, VIEWS, SUBS, SUBLABEL, TABOF. */
(() => {
  const ST = { st: null, sum: new Map(), t: null, fastUntil: 0, inflight: false, est: null, estT: null, set: null, proj: null, projects: [], hoursDirty: false, pl: null };
  const KEY = (c) => c.job_id + '|' + c.rel;
  const cid = (c) => c.clip_id || (c.job_id + '~' + encodeURIComponent(c.rel));
  const activePid = () => (S.st && S.st.project && S.st.project.id) || null;
  const RO_WHY = 'This page is read-only here. Open DIT+ on this Mac to find objects.';
  const WORDING = 'AI-estimated, not verified. Not found is not proof of absence.';
  const GATE = { clapperboard: 'found', 'color chart': 'possible' };
  const DAYS = [['mon', 'Mon'], ['tue', 'Tue'], ['wed', 'Wed'], ['thu', 'Thu'], ['fri', 'Fri'], ['sat', 'Sat'], ['sun', 'Sun']];
  const LABELS = [['full', 'Full', 'every label: 7 prompts per frame'], ['standard', 'Standard', 'people, slate and chart, vehicles: 3 prompts'], ['basic', 'Basic', 'people and animals: 1 prompt'], ['custom', 'Custom', 'the groups you tick and your own words']];
  const EVERY = [1, 2, 5, 10];

  async function get(path) {
    const r = await fetch('/api' + path); const j = await r.json().catch(() => ({}));
    if (!r.ok) { const e = new Error(j.error || r.statusText); e.status = r.status; throw e; }
    return j;
  }
  const post = (path, body) => api(path, body || {});
  const cap = (s) => String(s || '').charAt(0).toUpperCase() + String(s || '').slice(1);
  const left = (sec) => (sec < 5400 ? Math.max(1, Math.round(sec / 60)) + ' min' : sec < 36 * 3600 ? (sec / 3600).toFixed(1) + ' h' : (sec / 86400).toFixed(1) + ' days');
  const firstSentence = (t) => { const s = String(t || ''); const i = s.search(/[.:](\s|$)/); return i > 20 && i < 90 ? s.slice(0, i) : s.length > 90 ? s.slice(0, 88) + '...' : s; };

  /* ---------------------------------------------------------------- the one control: Find objects (scope: a project, some clips, everything) */
  function view(st, scope) {
    st = st || {}; const su = st.setup || {}, pr = st.progress || {}, text = st.text || '', back = st.backlog_clips || 0;
    if (S.ro) return { btn: 'Find objects', act: 'start', dis: true, label: RO_WHY, title: RO_WHY };
    if (su.running) return { btn: 'Setting up...', act: 'none', dis: true, label: su.line || 'Setting up the object finder on this Mac...', bar: su.pct == null ? null : su.pct, busy: true };
    if (su.need) return { btn: su.need.button || 'Fix it', act: su.need.consent ? 'consent' : 'setup', pri: true, label: firstSentence(su.need.line), title: su.need.line, more: true, need: su.need };
    if (/keeps failing/i.test(text)) return { btn: 'Fix it', act: 'fix', pri: true, label: 'The model keeps failing on this Mac. Fix it restarts it.', title: text, more: true };
    if (st.on && st.state === 'off' && text && !/is off$/i.test(text)) return { btn: 'Fix it', act: 'start', pri: true, label: firstSentence(text), title: text, more: true };
    if (st.paused && back) return { btn: 'Resume', act: 'resume', pri: true, label: pr.label || 'Paused', bar: pr.pct, stop: true };
    if (back && st.state === 'waiting') {
      const hard = /card copy|memory pressure|another program|model did not start|not known yet|retrying a frame|no verified copy|Waiting for the player proxy/i.test(text);
      const copy = /card copy/i.test(text);
      return { btn: hard ? 'Pause' : 'Run now anyway', act: hard ? 'pause' : 'runnow', pri: !hard, label: copy ? 'Waiting: a card copy is running. It goes on by itself after the copy.' : text.replace(/^Waiting:\s*/i, 'Waiting: '), title: text, bar: pr.pct, stop: true };
    }
    if (back) return { btn: 'Pause', act: 'pause', label: pr.label || 'Analyzing', bar: pr.pct, stop: true };
    return { btn: 'Find objects', act: 'start', pri: true, label: scope && scope.clips ? '' : 'Finds people, cars, slates and more in every clip not analyzed yet.' };
  }
  function goInner(scope) {
    const v = view(ST.st, scope);
    const bar = v.bar == null ? '<span class="loc-bar" aria-hidden="true"><i style="width:0"></i></span>'
      : `<span class="loc-bar on" role="progressbar" aria-label="Object finder progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(v.bar)}"><i style="width:${Math.max(0, Math.min(100, v.bar))}%"></i></span>`;
    return `<button type="button" class="btn ${v.pri ? 'pri' : ''} loc-main" data-loc="${v.act}" ${v.dis ? 'disabled' : ''} ${v.busy ? 'aria-busy="true"' : ''} title="${esc(v.title || v.btn)}">${esc(v.btn)}</button>
      <span class="loc-lbl" role="status" aria-live="polite" title="${esc(v.title || v.label || '')}">${esc(v.label || '')}</span>
      <span class="loc-side">${v.stop ? '<button type="button" class="btn ghost loc-mini" data-loc="stop" title="Stop: what was analyzed is kept">Stop</button>' : ''}${v.more ? '<button type="button" class="btn ghost loc-mini" data-loc="log">Show details</button>' : ''}</span>${bar}`;
  }
  const goHtml = (scope, extra) => `<div class="loc-go ${extra || ''}" data-loc-go data-scope="${esc(JSON.stringify(scope || {}))}" role="group" aria-label="Find objects">${goInner(scope)}</div>`;
  const scopeOf = (el) => { try { return JSON.parse(el.closest('[data-loc-go]').dataset.scope || '{}'); } catch (e) { return {}; } };
  function paintGo() { $$('[data-loc-go]').forEach((el) => { const sc = scopeOf(el.firstElementChild || el), h = goInner(sc); if (el.__h !== h) { const f = document.activeElement && el.contains(document.activeElement) ? document.activeElement.dataset.loc : null; el.innerHTML = h; el.__h = h; if (f) { const b = el.querySelector(`[data-loc="${f}"]`) || el.querySelector('.loc-main'); if (b && !b.disabled) b.focus({ preventScroll: true }); } } }); }

  /* ---------------------------------------------------------------- actions (one listener for every control on the page) */
  async function start(scope, opts) {
    opts = opts || {};
    try {
      const r = await post(opts.consent ? '/locate/setup' : '/locate/start', { ...(scope || {}), ...(opts.consent ? { consent: true } : {}), ...(opts.extra || {}) });
      if (r.state) ST.st = r.state; else await refresh();
      if (r.setup && (r.setup.running || r.setup.need)) { ST.fastUntil = Date.now() + 15 * 60e3; toast(r.setup.need ? 'The object finder needs one step from you: see the button.' : 'Setting up the object finder on this Mac. It starts by itself when ready.', 4000); }
      else if (r.queued) { ST.fastUntil = Date.now() + 60e3; toast(`Finding objects in ${r.queued} clip${r.queued > 1 ? 's' : ''}.`, 3000); }
      else nothingToStart(scope, r.skipped || {});
      paintAll(); kick(800);
      return r;
    } catch (e) { refusal(e, (f) => start(scope, f ? { ...opts, extra: { ...(opts.extra || {}), [f]: true } } : opts)); }
  }
  async function runNow(scope) {
    try {
      let r = await post('/locate/start', scope || {});
      if (!r.queued && !(r.setup && (r.setup.running || r.setup.need)) && scope && Object.keys(scope).length) r = await post('/locate/start', {});
      if (r.state) ST.st = r.state; else await refresh();
      if (r.setup && (r.setup.running || r.setup.need)) { ST.fastUntil = Date.now() + 15 * 60e3; toast(r.setup.need ? 'The object finder needs one step from you: see the button.' : 'Setting up the object finder on this Mac. It starts by itself when ready.', 4000); }
      else { ST.fastUntil = Date.now() + 60e3; toast(r.queued ? `Finding objects in ${r.queued} clip${r.queued > 1 ? 's' : ''} now.` : 'Running now.', 3000); }
      paintAll(); kick(500);
      return r;
    } catch (e) { refusal(e, (f) => runNow(f ? { ...(scope || {}), [f]: true } : scope)); }
  }
  function nothingToStart(scope, sk) {
    const one = scope && (scope.clip || (scope.clips && scope.clips.length === 1));
    if (sk.no_copy && !sk.done) askMsg(`${one ? 'This clip has' : sk.no_copy + ' clips have'} no verified copy on a drive connected to this Mac. Connect the drive with the copy, then press Find objects again.`, 'Try again', () => start(scope));
    else if (sk.done && one) askMsg('This clip already has a result. Re-analyze it to look again with the current settings; the result now stays in its history.', 'Re-analyze', () => reanalyze(scope.clips ? scope.clips[0] : scope.clip));
    else if (sk.done) askMsg(`Every clip here already has a result${sk.no_copy ? ` (${sk.no_copy} more have no verified copy on a connected drive)` : ''}. To look again with other settings, use Re-analyze with new settings.`, 'Open the settings', () => show('objects'));
    else toast('No video clips to look at here yet. They appear after the first offload.', 4500);
  }
  const needsSetupErr = (e) => !!(e && e.message && /model|python|not on this Mac|not been checked|is off|set up/i.test(e.message));
  async function reanalyze(id, body) {
    try {
      const r = await post('/locate/analyze', { clip: id, reanalyze: true, ...(body || {}) });
      ST.fastUntil = Date.now() + 60e3; toast(r.note ? cap(r.note) + '.' : 'Re-analyzing. The earlier result stays in the clip\'s history.', 4000); kick(500); return r;
    } catch (e) {
      if (needsSetupErr(e)) askMsg(e.message, 'Set it up and start', () => start({ clips: [id] }, { consent: false }));
      else refusal(e, (f) => reanalyze(id, f ? { ...(body || {}), [f]: true } : body));
    }
  }
  /* a refusal is never a dead end: the server's sentence carries the fix; a confirm flag the server names becomes the "do it anyway" button; else Try again */
  function refusal(e, again) {
    const flag = e && (e.confirm || (e.canForce ? 'force' : ''));
    if (flag && !S.ro) { askMsg(e.message, e.confirmLabel || 'Do it anyway', () => again(flag)); return; }
    askMsg(e && e.message ? cap(e.message) : 'That did not work.', 'Try again', () => again());
  }
  async function control(what, body) {
    try {
      const r = await post('/locate/' + what, body || {});
      if (r.state) ST.st = Object.assign(ST.st || {}, r.state);
      if (what === 'stop') KIT.undo(body && (body.clip || body.clips) ? 'Stopped this clip. What was analyzed is kept.' : 'Stopped. What was analyzed is kept.', async () => { if (body && (body.clip || body.clips)) await post('/locate/start', body); else await post('/locate/resume', {}); kick(300); });
      else if (what === 'fix') toast('Restarted the object finder. It goes on with the next frame.', 3500);
      else toast(what === 'pause' ? 'Paused. Resume goes on where it stopped.' : 'Going on.', 2500);
      await refresh(); paintAll();
    } catch (e) { refusal(e, (f) => control(what, f ? { ...(body || {}), [f]: true } : body)); }
  }
  async function showLog() {
    const d = KIT.drawer({ title: 'Object finder: details', sub: 'What it did and why it waits, on this Mac', html: '<p class="muted small">Loading...</p>', foot: '<button type="button" class="btn" data-loc="fix">Fix it</button><button type="button" class="btn" data-loc="doctor">Check this Mac</button><button type="button" class="btn pri" data-drw-x>Close</button>' });
    try {
      const [lg, st] = await Promise.all([get('/locate/log?n=80'), get('/locate/state')]);
      const ev = (lg.events || []).slice().reverse(), s = lg.stats || {}, su = st.setup || {};
      d.set(`<section class="drw-sec"><h3>Now</h3><p>${esc(st.text || 'Idle')}${st.paused ? ' (paused)' : ''}</p>${su.need ? `<p class="small">${esc(su.need.line)}</p><p><button type="button" class="btn pri" data-loc="${su.need.consent ? 'consent' : 'setup'}">${esc(su.need.button || 'Fix it')}</button></p>` : ''}
        <p class="small muted">${esc([st.backlog_clips ? st.backlog_clips + ' clips waiting, about ' + left((st.progress || {}).eta_s || 0) + ' of work' : 'Nothing waiting', st.s_label].filter(Boolean).join(' · '))}</p></section>
        <section class="drw-sec"><h3>So far</h3><p class="small">${esc(['clips done ' + (s.clips_done || 0), 'frames asked ' + (s.units || 0), s.timeouts ? 'slow answers ' + s.timeouts : '', s.slow_prompts ? 'slow frames ' + s.slow_prompts : ''].filter(Boolean).join(' · '))}</p></section>
        <section class="drw-sec"><h3>Recent steps</h3>${ev.length ? `<ol class="loc-log">${ev.map((x) => `<li><span class="mono">${esc(x.t)}</span> ${esc(x.text)}</li>`).join('')}</ol>` : '<p class="muted small">Nothing yet.</p>'}</section>`);
    } catch (e) { d.set(`<p class="note bad">The details did not load: ${esc(e.message)}</p><p><button type="button" class="btn" data-loc="log">Try again</button></p>`); }
  }
  async function showDoctor(host) {
    const d = host ? null : KIT.drawer({ title: 'Check this Mac', sub: 'Everything the object finder needs, in plain words', html: '<p class="muted small">Checking...</p>', foot: '<button type="button" class="btn pri" data-drw-x>Close</button>' });
    const set = (h) => (d ? d.set(h) : (host.innerHTML = h));
    try {
      const r = await get('/locate/doctor'), py = r.python || {}, im = r.imports, md = r.model || {}, lk = r.lock || {}, mem = r.memory || {}, fw = (lk.foreign_workers || []).length;
      const gb = mem.avail_gb != null ? mem.avail_gb : mem.available_gb;
      const items = [
        ['Python for the model', !!py.ok, py.ok ? py.path : 'Not found yet. Set it up builds one inside the app.'],
        ['Model packages', im ? !!im.ok : !!py.ok && null, im ? (im.ok ? 'Installed' + (im.torch ? ' (torch ' + im.torch + ')' : '') : 'The Python is there but misses packages. Set it up installs them.') : 'Checked once the Python is there.'],
        ['Model files', !!md.ok, md.ok ? 'Checked and unchanged' : (md.note || 'Not on this Mac yet.')],
        ['Model free to use', !fw, fw ? 'Another program has the object model loaded. It gives it back after its current shot.' : 'Free'],
        ['Memory', true, gb != null ? `About ${Math.round(gb)} GB free now` : 'Read by itself before each start'],
      ].filter((x) => x[1] !== null);
      const ok = items.every((x) => x[1]);
      set(`${ok ? '<p class="note ok">Everything is in place on this Mac.</p>' : '<p class="note">Something is missing. The button below sets it up from here.</p>'}
        <ul class="loc-doc">${items.map(([k, v, n]) => `<li class="${v ? 'ok' : 'bad'}"><b>${esc(k)}</b> <span>${v ? 'OK' : 'Needs a fix'}</span><small>${esc(n || '')}</small></li>`).join('')}</ul>
        ${ok ? '' : '<p><button type="button" class="btn pri" data-loc="consent">Set it up on this Mac</button></p>'}`);
    } catch (e) { set(`<p class="note bad">The check did not run: ${esc(e.message)}</p><p><button type="button" class="btn" data-loc="doctor">Try again</button></p>`); }
  }
  function filterByChip(lab) {
    if (!lab) return;
    const tok = /\s/.test(lab) ? `object:"${lab}"` : 'object:' + lab;
    const lq = $('#main #lq'), L = window.DITSlate && DITSlate.L;
    if (lq && L) { lq.value = tok; L.q = tok; DITSlate.reload(); }
    else location.hash = '#library?q=' + encodeURIComponent(tok);
  }
  document.addEventListener('click', (ev) => {
    const b = ev.target.closest && ev.target.closest('[data-loc]'); if (!b || b.disabled) return;
    const a = b.dataset.loc, host = b.closest('[data-loc-go]'), scope = host ? scopeOf(b) : {};
    const row = b.closest('[data-loc-id]'), id = row && row.dataset.locId;
    if (['start', 'runnow', 'consent', 'setup', 'pause', 'resume', 'stop', 'fix', 'log', 'doctor', 'find', 'refind', 'stopclip', 'more', 'chip', 'selfind', 'boxes', 'plfind', 'none'].indexOf(a) < 0) return;
    ev.preventDefault(); ev.stopPropagation();
    if (S.ro && !['log', 'doctor', 'more', 'boxes', 'chip', 'none'].includes(a)) { toast(RO_WHY, 4000); return; }
    if (a === 'start') start(scope);
    else if (a === 'runnow') runNow(scope);
    else if (a === 'consent') start(scope, { consent: true });
    else if (a === 'setup') post('/locate/setup', scope).then((r) => { ST.fastUntil = Date.now() + 15 * 60e3; if (r.state) ST.st = r.state; paintAll(); kick(500); }).catch((e) => refusal(e, () => b.click()));
    else if (['pause', 'resume', 'fix'].includes(a)) control(a);
    else if (a === 'stop') control('stop', host && (scope.clip || scope.clips) ? scope : undefined);
    else if (a === 'log') showLog();
    else if (a === 'doctor') showDoctor();
    else if (a === 'find') start({ clips: [id] });
    else if (a === 'refind') askMsg('Re-analyze this clip with the current settings? The result now stays in its history; the new one takes over once its first frames are done.', 'Re-analyze', () => reanalyze(id));
    else if (a === 'stopclip') control('stop', { clips: [id] });
    else if (a === 'more') moreLabels(b, id);
    else if (a === 'chip') filterByChip(b.dataset.label);
    else if (a === 'selfind') selFind();
    else if (a === 'boxes') toggleBoxes(b);
    else if (a === 'plfind') { const c = ST.pl && ST.pl.c; if (c) start({ clips: [cid(c)] }); }
  }, true);
  document.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter' && ev.key !== ' ') return;
    const b = ev.target && ev.target.closest && ev.target.closest('[data-loc="chip"]'); if (!b) return;
    ev.preventDefault(); ev.stopPropagation(); filterByChip(b.dataset.label);
  }, true);

  /* ---------------------------------------------------------------- a card's objects row (fixed height; same row on every card so nothing moves) */
  const chip = (l) => `<span class="loc-chip${GATE[l.label] === 'possible' ? ' maybe' : ''}" role="button" tabindex="0" data-loc="chip" data-label="${esc(l.label)}" title="${esc(cap(l.label))}: found in ${l.frames} of ${l.of_frames} analyzed frames${GATE[l.label] === 'possible' ? ' (possible: this label is not proven yet)' : ''}. Click to filter. ${WORDING}">${esc(l.label)}${GATE[l.label] === 'possible' ? '?' : ''}</span>`;
  function rowInner(s) {
    s = s || { state: 'none', labels: [] };
    const labs = s.labels || [], pct = s.pct == null ? null : Math.round(s.pct);
    let txt = '', btn = null, bar = null, cls = '';
    const q = s.queue;
    if (s.state === 'running') { txt = s.frames_total ? `Analyzing ${s.frames_done || 0} of ${s.frames_total} frames` : 'Analyzing...'; btn = ['stopclip', 'Stop']; bar = pct || 0; cls = 'run'; }
    else if (s.state === 'queued') { txt = q && q.explicit ? 'Next in line' : 'Waiting in line'; btn = ['stopclip', 'Stop']; bar = pct; cls = 'wait'; }
    else if (s.state === 'stopped') { txt = `Stopped${pct != null ? ' at ' + pct + '%' : ''}`; btn = ['find', 'Resume']; }
    else if (s.state === 'failed') { txt = 'Could not analyze'; btn = ['refind', 'Try again']; cls = 'bad'; }
    else if (s.state === 'partial') { btn = ['find', 'Continue']; }
    else if (s.state === 'complete') { btn = ['refind', 'Re-analyze']; }
    else { txt = 'Not analyzed yet'; btn = ['find', 'Find objects']; cls = 'none'; }
    let body;
    if (labs.length && !['none', 'failed'].includes(s.state)) body = `<span class="loc-chips">${labs.slice(0, 3).map(chip).join('')}${labs.length > 3 ? `<button type="button" class="loc-plus" data-loc="more" aria-label="All ${labs.length} objects">+${labs.length - 3}</button>` : ''}</span>`;
    else if ((s.state === 'complete' || s.state === 'partial') && !labs.length) body = '<span class="loc-txt muted">no objects found</span>';
    else body = '';
    const cov = pct != null && pct < 100 && ['partial', 'running', 'queued', 'stopped'].includes(s.state) && labs.length ? `<span class="loc-cov" title="analyzed ${pct}% of frames so far">${pct}%</span>` : '';
    const t = txt ? `<span class="loc-txt">${esc(txt)}</span>` : '';
    const pb = bar == null ? '' : `<span class="loc-pb" role="progressbar" aria-label="Objects analyzed" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${bar}"><i style="width:${bar}%"></i></span>`;
    return `<span class="loc-l ${cls}">${body || t}${body && t ? '' : ''}${cov}</span>${btn ? `<button type="button" class="loc-b" data-loc="${btn[0]}" ${S.ro ? `disabled title="${esc(RO_WHY)}"` : ''}>${esc(btn[1])}</button>` : ''}${pb}`;
  }
  function cardRow(c) {
    if (!c || c.kind === 'sound' || c.kind === 'other') return '<div class="cc-ob" aria-hidden="true"></div>';
    const k = KEY(c); if (c.locate) ST.sum.set(k, c.locate);
    return `<div class="cc-ob" data-loc-k="${esc(k)}" data-loc-id="${esc(cid(c))}" aria-label="Objects">${rowInner(ST.sum.get(k))}</div>`;
  }
  /* the list view: the same row inside the chips line */
  const listChips = (c) => (!c || c.kind === 'sound' ? '' : `<span class="loc-lrow" data-loc-k="${esc(KEY(c))}" data-loc-id="${esc(cid(c))}">${(c.locate && ST.sum.set(KEY(c), c.locate), rowInner(ST.sum.get(KEY(c))))}</span>`);
  function paintRows() {
    $$('[data-loc-k]').forEach((el) => {
      const s = ST.sum.get(el.dataset.locK); if (!s) return;
      const h = rowInner(s);
      if (el.__h !== h) {
        const act = document.activeElement && el.contains(document.activeElement) ? { loc: document.activeElement.dataset.loc, lab: document.activeElement.dataset.label } : null;
        el.innerHTML = h; el.__h = h;
        if (act && act.loc) {
          const q = act.lab ? `[data-loc="${CSS.escape(act.loc)}"][data-label="${CSS.escape(act.lab)}"]` : `[data-loc="${CSS.escape(act.loc)}"]`;
          const f = el.querySelector(q) || el.querySelector('.loc-b');
          if (f && !f.disabled) f.focus({ preventScroll: true });
        }
      }
    });
  }
  function moreLabels(btn) {
    const el = btn.closest('[data-loc-k]'), s = el && ST.sum.get(el.dataset.locK), labs = (s && s.labels) || [];
    KIT.pop(btn, `<b>Objects in this clip</b><ul class="loc-poplist">${labs.map((l) => `<li>${esc(l.label)}${GATE[l.label] === 'possible' ? ' (possible)' : ''} <small class="muted">found in ${l.frames} of ${l.of_frames} frames</small></li>`).join('')}</ul><small class="muted">${esc(WORDING)}</small>`);
  }

  /* ---------------------------------------------------------------- the selection: Find objects in the ticked clips */
  function selFind() {
    const L = window.DITSlate && DITSlate.L; if (!L || !L.sel.size) { toast('Tick some clips first.', 2500); return; }
    const ids = [...L.sel].map(DITSlate.find).filter((c) => c && c.kind !== 'sound').map(cid);
    if (!ids.length) { toast('The ticked items are sound files: objects are found in video clips.', 3500); return; }
    start({ clips: ids });
  }
  const selButton = () => `<button type="button" class="btn" data-loc="selfind" ${S.ro ? `disabled title="${esc(RO_WHY)}"` : 'title="Find objects in the ticked clips, now, with the current settings"'}>Find objects</button>`;

  /* ---------------------------------------------------------------- the clip Details: objects, coverage, history, and "other settings for this run" */
  const drawerSection = (c) => (!c || c.kind === 'sound' ? '' : `<section class="drw-sec loc-dk" id="loc-dk" data-loc-id="${esc(cid(c))}" aria-label="Objects"><h3>Objects</h3><div class="loc-dkb"><p class="muted small">Loading...</p></div></section>`);
  async function afterDrawer(d, c) {
    const sec = $('#loc-dk', d.el); if (!sec) return;
    const body = $('.loc-dkb', sec), id = cid(c);
    try {
      const r = await get('/locate/clip?id=' + encodeURIComponent(id)), s = r.summary || {}, labs = s.labels || [], eff = r.effective || {};
      const cov = s.pct == null ? 'Not analyzed yet.' : s.state === 'complete' ? 'Analyzed every sampled frame.' : `Analyzed ${Math.round(s.pct)}% of frames so far.`;
      const has = ['complete', 'partial', 'failed', 'stopped'].includes(s.state) || r.runs.length;
      body.innerHTML = `<p class="small">${esc(cov)}${s.skip_pct ? ` ${Math.round(s.skip_pct)}% of frames were near-duplicates and copied from the frame before.` : ''}</p>
        ${labs.length ? `<ul class="loc-dl">${labs.map((l) => `<li><b>${esc(l.label)}${GATE[l.label] === 'possible' ? ' (possible)' : ''}</b><span class="muted small">found in ${l.frames} of ${l.of_frames} analyzed frames</span></li>`).join('')}</ul>` : s.state === 'complete' ? '<p class="small muted">No objects found.</p>' : ''}
        <p class="small muted">${esc(WORDING)}</p>
        <div class="loc-dka">${has ? `<button type="button" class="btn" data-loc="refind" ${S.ro ? 'disabled' : ''}>Re-analyze</button>` : `<button type="button" class="btn pri" data-loc="find" ${S.ro ? 'disabled' : ''}>Find objects</button>`}${r.verified_copy ? '' : '<span class="small muted">No verified copy of this clip is on a drive connected to this Mac. Connect it to analyze here.</span>'}</div>
        <details class="loc-run1"><summary>Other settings for this run only</summary>${runForm(eff)}<div class="loc-r1f"><span class="small muted" data-loc-r1est aria-live="polite"></span><button type="button" class="btn pri" data-loc-r1go ${S.ro ? 'disabled' : ''}>Analyze with these settings</button></div></details>
        ${r.runs.length ? `<details class="loc-hist"><summary>History (${r.runs.length})</summary><ul>${r.runs.map((x) => `<li>${esc(x.ts || '')} · ${esc(x.state)}${x.shown ? ' · shown' : ''} · ${Math.round(x.pct)}%${x.quick ? ' · quick' : ''}<br><small class="muted">${esc(x.settings)}${x.errors ? ' · ' + x.errors + ' frames failed' : ''}</small></li>`).join('')}</ul></details>` : ''}`;
      const det = $('.loc-run1', body);
      const est = async () => { try { const o = readRun(det); const q = await post('/locate/analyze', { clip: id, dry_run: true, ...o }); $('[data-loc-r1est]', det).textContent = `About ${left(q.seconds || 0)} of work for this clip.`; } catch (e) { $('[data-loc-r1est]', det).textContent = cap(e.message); } };
      det.addEventListener('toggle', () => { if (det.open) est(); });
      det.addEventListener('change', (e) => { syncRunForm(det); est(); });
      det.addEventListener('input', (e) => { if (e.target.matches('input[type=number],textarea')) { clearTimeout(det.__t); det.__t = setTimeout(est, 300); } });
      const goBtn = $('[data-loc-r1go]', det);
      goBtn.addEventListener('click', async () => {
        if (goBtn.disabled) return;
        goBtn.disabled = true;
        try {
          const o = readRun(det), had = has;
          if (had) await reanalyze(id, o);
          else {
            try { await post('/locate/analyze', { clip: id, ...o }); toast('Analyzing this clip with these settings.', 3000); kick(500); }
            catch (e) {
              if (needsSetupErr(e)) askMsg(e.message, 'Set it up and start', () => start({ clips: [id] }, { consent: false }));
              else refusal(e, (f) => post('/locate/analyze', { clip: id, ...o, ...(f ? { [f]: true } : {}) }));
            }
          }
        } finally { if (!S.ro) goBtn.disabled = false; }
      });
      syncRunForm(det);
    } catch (e) { body.innerHTML = `<p class="small note">The objects of this clip did not load: ${esc(e.message)}</p>`; }
  }
  function runForm(o) {
    const lab = o.labels || 'full', ev = +o.every_s || 1, custom = EVERY.indexOf(ev) < 0;
    return `<div class="loc-rf"><fieldset><legend class="small muted">Labels</legend>${LABELS.map(([v, l]) => `<label class="chk"><input type="radio" name="loc-r1l" value="${v}" ${lab === v ? 'checked' : ''}> ${l}</label>`).join('')}</fieldset>
      <div class="loc-r1g" ${lab === 'custom' ? '' : 'hidden'}>${'ABCDEFG'.split('').map((g) => `<label class="chk"><input type="checkbox" data-r1g="${g}" ${(o.groups || []).includes(g) ? 'checked' : ''}> ${g}</label>`).join('')}<label class="f">Own words, one per line<textarea data-r1p rows="2" maxlength="2000">${esc((o.phrases || []).join('\n'))}</textarea></label></div>
      <fieldset><legend class="small muted">One frame every</legend>${EVERY.map((s) => `<label class="chk"><input type="radio" name="loc-r1e" value="${s}" ${!custom && ev === s ? 'checked' : ''}> ${s} s</label>`).join('')}<label class="chk"><input type="radio" name="loc-r1e" value="c" ${custom ? 'checked' : ''}> other</label><input type="number" class="loc-num" data-r1c min="0.5" max="600" step="0.5" value="${ev}" aria-label="Seconds between frames" ${custom ? '' : 'disabled'}></fieldset>
      <label class="chk"><input type="checkbox" data-r1d ${o.dedupe !== false ? 'checked' : ''}> Skip near-duplicate frames</label><label class="chk"><input type="checkbox" data-r1q> Quick: only the first, middle and last frame</label></div>`;
  }
  function syncRunForm(det) { const l = ($('input[name=loc-r1l]:checked', det) || {}).value, g = $('.loc-r1g', det); if (g) g.hidden = l !== 'custom'; const c = $('[data-r1c]', det), e = ($('input[name=loc-r1e]:checked', det) || {}).value; if (c) c.disabled = e !== 'c'; }
  function readRun(det) {
    const l = ($('input[name=loc-r1l]:checked', det) || {}).value || 'full', e = ($('input[name=loc-r1e]:checked', det) || {}).value;
    const o = { labels: l, every_s: e === 'c' ? +$('[data-r1c]', det).value : +e, dedupe: $('[data-r1d]', det).checked, quick: $('[data-r1q]', det).checked };
    if (l === 'custom') { o.groups = $$('[data-r1g]', det).filter((x) => x.checked).map((x) => x.dataset.r1g); o.phrases = $('[data-r1p]', det).value.split('\n').map((x) => x.trim()).filter(Boolean); }
    return o;
  }

  /* ---------------------------------------------------------------- Find in the picture (plain words -> the object filter) */
  const findInput = () => '<input id="lfind" type="search" class="loc-find" aria-label="Find in the picture" placeholder="Find in the picture: car, door, steering wheel" autocomplete="off">';
  let findT = null;
  async function findChanged(v) {
    const L = window.DITSlate && DITSlate.L; if (!L) return;
    const msg = $('#lmsg'); v = String(v || '').trim();
    if (!v) { L.objq = ''; KIT.say(msg, ''); await DITSlate.reload(); return; }
    try {
      const pidv = activePid(), r = await get('/locate/search?q=' + encodeURIComponent(v) + (pidv ? '&project=' + pidv : ''));
      L.objq = r.labels.map((l) => (/\s/.test(l) ? `object:"${l}"` : 'object:' + l)).join(' ');
      KIT.say(msg, `Showing clips with ${r.labels.join(' or ')}${r.note ? '. ' + cap(r.note) : ''}. ${WORDING}`, '');
      await DITSlate.reload();
    } catch (e) {
      L.objq = 'object:"' + v.replace(/"/g, '') + '"'; await DITSlate.reload();
      KIT.say(msg, cap(e.message) + '.', 'bad');
    }
  }

  /* ---------------------------------------------------------------- Clips page: the toolbar control, the find box, the "per object" collections */
  function decorateLibrary() {
    const bar = $('#main .lib-bar'); if (!bar || bar.querySelector('[data-loc-go]')) return;
    const lq = $('#lq', bar); if (!lq) return;
    lq.insertAdjacentHTML('afterend', findInput());
    const pidv = activePid();
    bar.insertAdjacentHTML('beforeend', goHtml(pidv ? { project_id: pidv } : {}, 'loc-bar-go'));
    const f = $('#lfind', bar); f.addEventListener('input', () => { clearTimeout(findT); findT = setTimeout(() => findChanged(f.value), 350); });
    paintGo();
  }

  /* ---------------------------------------------------------------- Setup -> Project: the same control for the active project */
  function decorateProject() {
    if (S.view !== 'setup') return; const det = $('#pj-details'); if (!det || $('#pj-loc')) return;
    const p = S.st && S.st.project; if (!p) return;
    det.insertAdjacentHTML('afterend', `<div class="loc-proj" id="pj-loc"><span class="small muted">Objects in the clips of ${esc(p.name)}</span>${goHtml({ project_id: p.id })}</div>`);
  }

  /* ---------------------------------------------------------------- the player: Objects (boxes on demand) and Find objects for this clip */
  function player(P) {
    ST.pl = { c: P.c, on: false, data: null, root: P.root, last: -1 };
    const tools = $('.pl-tools', P.root); if (!tools || $('[data-loc=boxes]', tools)) return;
    tools.insertAdjacentHTML('beforeend', `<button type="button" class="btn pl-tg" data-loc="boxes" aria-pressed="false" title="Show the objects found in the frame at the playhead"><i class="ck" aria-hidden="true"></i><span>Objects</span></button><button type="button" class="btn" data-loc="plfind" ${S.ro ? 'disabled' : ''} title="Find objects in this clip now">Find objects</button>`);
    const fr = $('#pl-frame', P.root); if (fr && !$('.loc-ov', fr)) fr.insertAdjacentHTML('beforeend', '<div class="loc-ov" hidden aria-hidden="true"></div><div class="loc-ovn" role="status" aria-live="polite" hidden></div>');
  }
  async function toggleBoxes(b) {
    const p = ST.pl; if (!p || !document.contains(p.root)) return;
    p.on = !p.on; b.setAttribute('aria-pressed', String(p.on));
    const ov = $('.loc-ov', p.root), nt = $('.loc-ovn', p.root); ov.hidden = !p.on; nt.hidden = !p.on;
    if (!p.on) return;
    if (!p.data) { nt.textContent = 'Loading the objects...'; try { p.data = await get('/locate/boxes?clip=' + encodeURIComponent(cid(p.c))); } catch (e) { nt.textContent = cap(e.message); return; } }
    p.last = -2; drawBoxes();
  }
  function drawBoxes() {
    const p = ST.pl; if (!p || !p.on || !document.contains(p.root) || !window.DITPlayer) return;
    const s = DITPlayer.state(); if (!s) return; const tms = Math.round((s.frame / (s.fps || 25)) * 1000);
    const fr = p.data && p.data.frames || [], ov = $('.loc-ov', p.root), nt = $('.loc-ovn', p.root);
    if (!fr.length) { ov.innerHTML = ''; nt.textContent = p.data && p.data.note ? p.data.note : 'No objects found in this clip.'; return; }
    let pick = null; for (const f of fr) { if (f.t_ms <= tms) pick = f; else break; }
    if (!pick || tms - pick.t_ms > (p.data.span_ms || 1000) * 2) { if (p.last !== -1) { ov.innerHTML = ''; nt.textContent = 'No analyzed frame near the playhead.'; p.last = -1; } return; }
    if (p.last === pick.t_ms) return; p.last = pick.t_ms;
    const sec = pick.t_ms / 1000, mm = Math.floor(sec / 60), ss = Math.floor(sec % 60);
    ov.innerHTML = pick.boxes.map((x) => `<span class="loc-box${x[2] < 40 ? ' flip' : ''}" style="left:${x[1] / 10}%;top:${x[2] / 10}%;width:${(x[3] - x[1]) / 10}%;height:${(x[4] - x[2]) / 10}%"><b>${esc(x[0])}${GATE[x[0]] === 'possible' ? '?' : ''}</b></span>`).join('');
    nt.textContent = `Boxes from the frame at ${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')} (not tracked)${p.data.note ? ' · ' + p.data.note : ''}`;
  }
  setInterval(() => { if (ST.pl && ST.pl.on) drawBoxes(); }, 250);

  /* ---------------------------------------------------------------- polling: state + the visible cards, fast while something runs, slow otherwise, never while hidden */
  async function refresh() { try { ST.st = await get('/locate/state'); } catch (e) { /* an older server without the route: nothing to show */ } }
  async function tick() {
    ST.t = null; if (ST.inflight) { ST.again = true; return; }                     /* asked again while a poll is out: one more right after it */
    if (document.hidden) { kick(5000); return; }
    const onPage = !!$('[data-loc-go], [data-loc-k], #loc-set'); if (!onPage) { kick(5000); return; }
    ST.inflight = true;
    try {
      await refresh();
      const ids = [...new Set($$('[data-loc-id][data-loc-k]').map((el) => el.dataset.locId))].slice(0, 300);
      const busy = ST.st && (ST.st.backlog_clips || (ST.st.setup && ST.st.setup.running));
      if (ids.length && (busy || Date.now() < ST.fastUntil || !ST.cardsAt || Date.now() - ST.cardsAt > 30e3)) {
        const r = await get('/locate/clips?ids=' + ids.map(encodeURIComponent).join(',')).catch(() => null);
        if (r && r.clips) { Object.entries(r.clips).forEach(([id, s]) => { const el = $(`[data-loc-id="${CSS.escape(id)}"]`); if (el) ST.sum.set(el.dataset.locK, s); }); ST.cardsAt = Date.now(); }
      }
      paintAll();
      if ($('#loc-set')) paintSetStatus();
    } catch (e) { console.warn('object finder poll', e); }
    finally { ST.inflight = false; }
    const busy = ST.st && (ST.st.backlog_clips || (ST.st.setup && ST.st.setup.running));
    if (ST.again) { ST.again = false; kick(50); return; }
    kick(busy || Date.now() < ST.fastUntil ? 2000 : 10000);
  }
  function kick(ms) { clearTimeout(ST.t); ST.t = setTimeout(tick, ms == null ? 2000 : ms); }
  function paintAll() { paintGo(); paintRows(); }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) kick(200); });
  document.addEventListener('dit-view', () => kick(400));
  window.addEventListener('hashchange', async () => {
    const h = location.hash || ''; if (h.indexOf('#library') !== 0) return;
    const qm = h.indexOf('?'), q = qm >= 0 ? (new URLSearchParams(h.slice(qm + 1)).get('q') || '') : '';
    if (typeof S !== 'undefined' && S.view !== 'library' && typeof show === 'function') { await show('library'); return; }
    const lq = $('#main #lq'), L = window.DITSlate && DITSlate.L;
    if (lq && L) { lq.value = q; L.q = q; DITSlate.reload(); }
  });
  const mo = new MutationObserver(() => { decorateLibrary(); decorateProject(); });
  const mainEl = document.getElementById('main'); if (mainEl) mo.observe(mainEl, { childList: true, subtree: true });

  /* ---------------------------------------------------------------- Settings -> Objects */
  if (typeof SUBS !== 'undefined' && !SUBS.settings.includes('objects')) { SUBS.settings.splice(1, 0, 'objects'); SUBLABEL.objects = 'Objects'; TABOF.objects = 'settings'; }
  const setTick = (el, ok, text) => { const t = el && el.closest('.loc-f') && el.closest('.loc-f').querySelector('.loc-tick'); if (t) { t.textContent = text || (ok ? 'Saved' : ''); t.className = 'loc-tick ' + (ok ? 'ok' : 'bad'); clearTimeout(t.__t); if (ok) t.__t = setTimeout(() => { t.textContent = ''; }, 2500); } };
  function tradeHtml(o, scopeLbl) {
    const lab = o.labels || 'full', ev = +o.every_s || 1, custom = EVERY.indexOf(ev) < 0, G = (ST.set && ST.set.groups) || {};
    return `<div class="loc-f"><fieldset class="loc-fs"><legend>Labels</legend><div class="loc-opts">${LABELS.map(([v, l, t]) => `<label class="loc-opt"><input type="radio" name="loc-lab" value="${v}" ${lab === v ? 'checked' : ''}><span><b>${l}</b><small>${t}</small></span></label>`).join('')}</div></fieldset><span class="loc-tick" role="status"></span></div>
      <div class="loc-f loc-cust" ${lab === 'custom' ? '' : 'hidden'}><fieldset class="loc-fs"><legend>Custom: the groups to ask <small class="muted" id="loc-pcount">${ST.est ? `(${ST.est.prompts_per_frame} prompt${ST.est.prompts_per_frame === 1 ? '' : 's'} per frame)` : ''}</small></legend><div class="loc-grps">${Object.entries(G).map(([g, x]) => `<label class="chk" title="${esc(x.labels.join(', '))}"><input type="checkbox" data-loc-g="${esc(g)}" ${(o.groups || []).includes(g) ? 'checked' : ''}> ${esc(cap(x.name))}</label>`).join('')}</div>
        <label class="f">Your own words, one per line (8 per prompt)<textarea id="loc-phr" rows="3" maxlength="4000" placeholder="red umbrella&#10;coffee cup">${esc((o.phrases || []).join('\n'))}</textarea></label></fieldset><span class="loc-tick" role="status"></span></div>
      <div class="loc-f"><fieldset class="loc-fs"><legend>One frame every</legend><div class="loc-opts row1">${EVERY.map((s) => `<label class="loc-opt sm"><input type="radio" name="loc-ev" value="${s}" ${!custom && ev === s ? 'checked' : ''}><span><b>${s} s</b></span></label>`).join('')}<label class="loc-opt sm"><input type="radio" name="loc-ev" value="c" ${custom ? 'checked' : ''}><span><b>Other</b></span></label><input type="number" id="loc-evc" class="loc-num" min="0.5" max="600" step="0.5" value="${ev}" aria-label="Seconds between frames" ${custom ? '' : 'disabled'}></div></fieldset><span class="loc-tick" role="status"></span></div>
      <div class="loc-f"><label class="chk"><input type="checkbox" id="loc-dd" ${o.dedupe !== false ? 'checked' : ''}> Skip near-duplicate frames (a frame that looks like the last analyzed one copies its result)</label><span class="loc-tick" role="status"></span></div>
      <p class="loc-est" id="loc-est" aria-live="polite">${esc((ST.est && ST.est.line) || 'Working out the estimate...')}</p><p class="small muted">${esc(scopeLbl)} A change applies to clips not started yet; clips already done keep their results.</p>`;
  }
  function readTrade(host) {
    const lab = ($('input[name=loc-lab]:checked', host) || {}).value || 'full', ev = ($('input[name=loc-ev]:checked', host) || {}).value;
    const o = { labels: lab, every_s: ev === 'c' ? +$('#loc-evc', host).value : +ev, dedupe: $('#loc-dd', host).checked };
    if (lab === 'custom') { o.groups = $$('[data-loc-g]', host).filter((x) => x.checked).map((x) => x.dataset.locG); o.phrases = $('#loc-phr', host).value.split('\n').map((x) => x.trim()).filter(Boolean); }
    return o;
  }
  function estimate() {
    clearTimeout(ST.estT);
    ST.estT = setTimeout(async () => {
      const host = $('#loc-trade'); if (!host) return; const o = readTrade(host), q = new URLSearchParams({ labels: o.labels, every: o.every_s, dedupe: o.dedupe ? '1' : '0' });
      if (o.groups) q.set('groups', o.groups.join(',')); if (o.phrases) q.set('phrases', o.phrases.join('|')); if (ST.proj) q.set('project', ST.proj);
      const el = $('#loc-est');
      try { ST.est = await get('/locate/estimate?' + q.toString()); if (el) { el.textContent = ST.est.line; el.classList.remove('bad'); el.title = `${ST.est.prompts_per_frame} prompts per frame · ${ST.est.s_label} · ${ST.est.skip_label}`; } const pc = $('#loc-pcount'); if (pc) pc.textContent = `(${ST.est.prompts_per_frame} prompt${ST.est.prompts_per_frame === 1 ? '' : 's'} per frame)`; }
      catch (e) { if (el) { el.textContent = cap(e.message); el.classList.add('bad'); } }
    }, 300);
  }
  async function saveTrade(src) {
    const host = $('#loc-trade'), o = readTrade(host), over = ST.proj && $('#loc-over') && $('#loc-over').checked;
    if (ST.proj && !over) return;                       // the project follows the Mac default: nothing to save for it
    try { const r = await post('/locate/settings', over ? { ...o, project_id: ST.proj } : o); ST.set = r.settings; setTick(src, true); }
    catch (e) { setTick(src, false, cap(e.message)); }
  }
  async function viewObjects() {
    const m = $('#main');
    ST.proj = null;
    m.innerHTML = '<div id="loc-set" class="loc-set"><span class="skel"></span></div>';
    await Promise.all([refresh(), (async () => { ST.set = await get('/locate/settings'); })()]).catch((e) => { m.innerHTML = `<div class="note bad">The object finder settings did not load: ${esc(e.message)} <button class="btn" data-a="retryview">Try again</button></div>`; throw e; });
    paintSettings();
  }
  function paintSettings() {
    const host = $('#loc-set'); if (!host || !ST.set) return; const s = ST.set, dis = S.ro ? 'disabled' : '';
    const eff = s.mac;
    const sch = s.schedule || { mode: 'any', hours: [] }, hrs = (sch.hours && sch.hours.length ? sch.hours : [{ from: '03:00', to: '09:00', days: 'all' }]);
    host.innerHTML = `<h2 class="sec" data-sec="objects-now">Object finder</h2>
      <div class="panel loc-now"><div class="loc-nowl"><span class="loc-dot" id="loc-dot" aria-hidden="true"></span><span id="loc-stat" role="status" aria-live="polite">${esc((ST.st && ST.st.text) || '')}</span></div>${goHtml({}, 'loc-set-go')}
        <div class="loc-acts"><button type="button" class="btn" data-loc="log">Show details</button><button type="button" class="btn" data-loc="doctor">Check this Mac</button></div>
        <label class="chk loc-on"><input type="checkbox" id="loc-on" ${s.on ? 'checked' : ''} ${dis}> Find objects in new clips by themselves (after their copy is verified)</label>
        <p class="small muted">Runs on this Mac only, on its own graphics chip. Nothing leaves this Mac. Card copies, verifies and the player always go first. ${esc(WORDING)}</p></div>
      <h2 class="sec" data-sec="objects-trade">What it looks for</h2>
      <div class="panel" id="loc-trade">
        <div class="muted small" style="margin-bottom:8px">Default settings for this Mac. Per-project overrides moved to the <button type="button" class="linkbtn" data-go="project">Project tab</button>.</div>
        <div id="loc-tradeb">${tradeHtml(eff || {}, 'These are this Mac\'s settings for every project without its own.')}</div></div>
      <h2 class="sec" data-sec="objects-when">When it runs</h2>
      <div class="panel" id="loc-when"><div class="loc-f"><fieldset class="loc-fs"><legend>Schedule on this Mac</legend><div class="loc-opts">
        <label class="loc-opt"><input type="radio" name="loc-sch" value="any" ${sch.mode === 'any' ? 'checked' : ''} ${dis}><span><b>Any time</b><small>in the background, whenever this Mac is awake and on power</small></span></label>
        <label class="loc-opt"><input type="radio" name="loc-sch" value="hours" ${sch.mode === 'hours' ? 'checked' : ''} ${dis}><span><b>Only in these hours</b><small>keeps the Mac awake while a range is open</small></span></label>
        <label class="loc-opt"><input type="radio" name="loc-sch" value="manual" ${sch.mode === 'manual' ? 'checked' : ''} ${dis}><span><b>Only when I start it</b><small>Find objects starts it</small></span></label></div></fieldset><span class="loc-tick" role="status"></span></div>
        <div class="loc-hours" id="loc-hours" ${sch.mode === 'hours' ? '' : 'hidden'}><div class="loc-hrows" id="loc-hrows" role="list">${hrs.map(hourRow).join('')}</div><button type="button" class="btn" id="loc-hadd" ${dis}>Add hours</button><span class="loc-tick" id="loc-htick" role="status"></span></div>
        <p class="small muted">A change applies at once: a pass outside the new hours pauses after the frame it is on. "Find objects" on a clip or a project always runs at once.</p></div>
      <h2 class="sec" data-sec="objects-model">Model on this Mac</h2>
      <div class="panel" id="loc-model">${modelHtml(s)}</div>
      <h2 class="sec" data-sec="objects-more">More</h2>
      <div class="panel"><label class="chk"><input type="checkbox" id="loc-sum" ${s.summary ? 'checked' : ''} ${dis}> Send one summary line when a run of hours ends or the queue is empty</label>
        <label class="chk"><input type="checkbox" id="loc-rr" ${s.report_refresh ? 'checked' : ''} ${dis}> Refresh the card reports with the objects when they are ready</label>
        <div class="loc-acts"><button type="button" class="btn" id="loc-rref" ${dis}>Refresh reports with objects</button><span class="loc-tick" id="loc-rreftick" role="status"></span></div>
        <details class="loc-mem"><summary>Memory (advanced)</summary><div class="loc-memg">
          <label class="f">Start when this much memory is free (GB)<input type="number" id="loc-m1" min="1" max="128" step="0.5" value="${esc(s.memory.min_avail_gb == null ? 9 : s.memory.min_avail_gb)}" ${dis}></label>
          <label class="f">Keep going above (GB)<input type="number" id="loc-m2" min="0.5" max="64" step="0.5" value="${esc(s.memory.keep_avail_gb == null ? 1.5 : s.memory.keep_avail_gb)}" ${dis}></label>
          <label class="f">Leave memory after idle minutes<input type="number" id="loc-m3" min="0" max="240" step="1" value="${esc(s.memory.idle_unload_min == null ? 3 : s.memory.idle_unload_min)}" ${dis}></label></div><span class="loc-tick" id="loc-mtick" role="status"></span></details></div>`;
    wireSettings(host); estimate(); paintGo(); paintSetStatus();
  }
  async function mountProject(host, proj) {
    if (!host || !proj) return;
    ST.proj = proj.id;
    try {
      await Promise.all([refresh(), (async () => { ST.set = await get('/locate/settings?project=' + encodeURIComponent(proj.id)); })()]);
    } catch (e) {
      host.innerHTML = `<div class="note bad">Object finder settings did not load: ${esc(e.message)}</div>`;
      return;
    }
    const paintProj = () => {
      if (!host.isConnected || !ST.set) return;
      const s = ST.set, po = s.project, eff = s.effective || s.mac || {}, pn = proj.name || '', dis = S.ro ? 'disabled' : '';
      host.id = 'loc-trade';
      host.innerHTML = `<div class="row" style="margin-top:0;justify-content:space-between;align-items:center">${goHtml({ project_id: proj.id }, 'loc-proj-go')}<span class="muted small">Mac-wide schedule and model live in <button type="button" class="linkbtn" data-go="objects">Settings › Objects</button>.</span></div>
        <div class="loc-scope" style="margin-top:8px"><label class="chk"><input type="checkbox" id="loc-over" ${po ? 'checked' : ''} ${dis}> Use different settings for ${esc(pn)}</label></div>
        <div id="loc-tradeb" ${!po ? 'class="loc-off"' : ''}>${tradeHtml(eff, po ? `${pn} uses its own settings on this Mac.` : `${pn} uses this Mac's settings. Tick the box above to give it its own.`)}</div>
        <div class="loc-re"><button type="button" class="btn" id="loc-rean" ${dis}>Re-analyze with new settings...</button><span class="small muted" id="loc-reanm" role="status"></span></div>`;
      estimate(); paintGo();
    };
    paintProj();
    if (!host._locWired) {
      host._locWired = true;
      host.addEventListener('change', async (e) => {
        const t = e.target;
        if (t.id === 'loc-over') {
          try {
            if (t.checked) { const r = await post('/locate/settings', { ...readTrade(host), project_id: proj.id }); ST.set = r.settings; }
            else { const r = await post('/locate/settings/default', { project_id: proj.id }); ST.set = r.settings; }
            paintProj();
          } catch (er) { t.checked = !t.checked; refusal(er, () => t.click()); }
          return;
        }
        if (t.closest('#loc-trade')) {
          if (t.name === 'loc-lab') $('.loc-cust', host).hidden = t.value !== 'custom';
          if (t.name === 'loc-ev') $('#loc-evc', host).disabled = t.value !== 'c';
          estimate();
          if (t.name === 'loc-lab' && t.value === 'custom' && !$$('[data-loc-g]', host).some((x) => x.checked) && !$('#loc-phr', host).value.trim()) { setTick(t, false, 'Tick at least one group or type your own words; nothing is saved until then.'); return; }
          saveTrade(t);
        }
      });
      host.addEventListener('input', (e) => { if (e.target.id === 'loc-evc' || e.target.id === 'loc-phr') estimate(); });
      host.addEventListener('click', async (e) => {
        const b = e.target.closest('button'); if (!b) return;
        if (b.id === 'loc-rean') {
          const m = $('#loc-reanm', host);
          try {
            const r = await post('/locate/run', { project_id: proj.id, reanalyze: true });
            if (!r.other_settings) { m.textContent = `All ${r.clips} clips already match these settings. Nothing to re-analyze.`; return; }
            m.innerHTML = `${esc(r.other_settings)} of ${esc(r.clips)} clips were analyzed with other settings. Re-analyzing them is about ${esc(r.hours)} h of work. <button type="button" class="btn pri" id="loc-reango">Re-analyze ${esc(r.other_settings)} clips</button>`;
          } catch (er) { m.textContent = cap(er.message); }
          return;
        }
        if (b.id === 'loc-reango') {
          if (b.dataset.busy) return;
          b.dataset.busy = '1'; b.disabled = true;
          const m = $('#loc-reanm', host);
          try {
            const r = await post('/locate/run', { project_id: proj.id, reanalyze: true, confirm: true });
            m.textContent = `Started ${r.started} clips. Each takes over from its old result once it has looked at as many frames.`; kick(500);
          } catch (er) {
            delete b.dataset.busy; if (!S.ro) b.disabled = false;
            if (needsSetupErr(er)) askMsg(er.message, 'Set it up and start', () => start({ project_id: proj.id }, { consent: false }));
            else m.textContent = cap(er.message);
          }
        }
      });
    }
  }
  function hourRow(r) {
    const dd = r.days === 'all' || !r.days ? DAYS.map((d) => d[0]) : r.days, dis = S.ro ? 'disabled' : '';
    return `<div class="loc-hr" role="listitem"><label class="f">From<input type="time" data-h="from" value="${esc(r.from)}" ${dis}></label><label class="f">To<input type="time" data-h="to" value="${esc(r.to)}" ${dis}></label>
      <span class="loc-days" role="group" aria-label="Days">${DAYS.map(([v, l]) => `<label class="loc-day"><input type="checkbox" data-hd="${v}" ${dd.includes(v) ? 'checked' : ''} ${dis}><span>${l}</span></label>`).join('')}</span><button type="button" class="btn ghost" data-hrm ${dis} aria-label="Take out these hours">Take out</button></div>`;
  }
  function readHours() {
    return $$('#loc-hrows .loc-hr').map((r) => { const d = $$('[data-hd]', r).filter((x) => x.checked).map((x) => x.dataset.hd); return { from: $('[data-h=from]', r).value, to: $('[data-h=to]', r).value, days: d.length === 7 ? 'all' : d }; });
  }
  async function saveHours() {
    const t = $('#loc-htick');
    try { const r = await post('/locate/schedule', { mode: 'hours', hours: readHours() }); ST.set.schedule = r.schedule; if (t) { t.textContent = 'Saved'; t.className = 'loc-tick ok'; } }
    catch (e) { if (t) { t.textContent = cap(e.message); t.className = 'loc-tick bad'; } }
  }
  function modelHtml(s) {
    const md = s.model || {}, su = (ST.st && ST.st.setup) || {}, dis = S.ro ? 'disabled' : '';
    const state = md.ok ? '<span class="chip ok">Ready</span>' : '<span class="chip warn">Not set up yet</span>';
    return `<div class="loc-mrow">${state} <span class="small">${esc(md.ok ? 'The object model and its Python are on this Mac.' : (md.note || 'The object model is not on this Mac yet. It is a separate download of about 7.3 GB.'))}</span></div>
      <div class="loc-setupline" id="loc-setupline" role="status" aria-live="polite">${esc(su.line || '')}</div>
      <div class="loc-acts">${md.ok ? `<button type="button" class="btn" data-loc="setup" ${dis}>Check the files again</button>` : `<button type="button" class="btn pri" data-loc="consent" ${dis}>Set it up on this Mac</button>`}</div>
      <p class="small muted">The model has a research, non-commercial license; pressing Set it up is your agreement to it. It downloads once from its public page and stays on this Mac.</p>
      <details class="loc-adv"><summary>Use a model folder that is already on this Mac</summary><div class="loc-advg">
        <label class="f">Model folder<input id="loc-md" value="${esc(md.dir || '')}" placeholder="the folder that holds config.json and the weights" ${dis}></label>
        <label class="f">Python of its environment<input id="loc-py" value="${esc(md.python || '')}" placeholder="found by itself when empty" ${dis}></label>
        <button type="button" class="btn" id="loc-mdsave" ${dis}>Use these</button><span class="loc-tick" id="loc-mdtick" role="status"></span></div></details>`;
  }
  function paintSetStatus() {
    const st = ST.st || {}, el = $('#loc-stat'), dot = $('#loc-dot'); if (el) el.textContent = st.text || '';
    if (dot) dot.className = 'loc-dot ' + (st.state === 'running' || st.state === 'worked' ? 'run' : st.state === 'waiting' ? 'wait' : st.state === 'off' ? 'off' : '');
    const sl = $('#loc-setupline'); if (sl) sl.textContent = (st.setup && (st.setup.running || st.setup.need)) ? (st.setup.line || '') : '';
  }
  function wireSettings(host) {
    host.addEventListener('change', async (e) => {
      const t = e.target;
      if (t.id === 'loc-on') { try { await post('/locate/settings', { on: t.checked }); toast(t.checked ? 'New clips will be analyzed by themselves.' : 'New clips are left alone. Find objects still works on demand.', 3000); } catch (er) { t.checked = !t.checked; refusal(er, () => t.click()); } return; }
      if (t.id === 'loc-sum' || t.id === 'loc-rr') { try { await post('/locate/settings', { [t.id === 'loc-sum' ? 'summary' : 'report_refresh']: t.checked }); toast('Saved.', 1500); } catch (er) { t.checked = !t.checked; toast(er.message, 5000); } return; }
      if (t.id === 'loc-proj') { ST.proj = t.value || null; ST.set = await get('/locate/settings' + (ST.proj ? '?project=' + ST.proj : '')).catch(() => ST.set); paintSettings(); return; }
      if (t.id === 'loc-over') {
        try { if (t.checked) { const r = await post('/locate/settings', { ...readTrade($('#loc-trade')), project_id: ST.proj }); ST.set = r.settings; } else { const r = await post('/locate/settings/default', { project_id: ST.proj }); ST.set = r.settings; } paintSettings(); }
        catch (er) { t.checked = !t.checked; refusal(er, () => t.click()); }
        return;
      }
      if (t.name === 'loc-sch') { $('#loc-hours').hidden = t.value !== 'hours'; try { const r = await post('/locate/schedule', t.value === 'hours' ? { mode: 'hours', hours: readHours() } : { mode: t.value }); ST.set.schedule = r.schedule; setTick(t, true); } catch (er) { setTick(t, false, cap(er.message)); } return; }
      if (t.closest('#loc-hrows')) { saveHours(); return; }
      if (['loc-m1', 'loc-m2', 'loc-m3'].includes(t.id)) { const k = { 'loc-m1': 'min_avail_gb', 'loc-m2': 'keep_avail_gb', 'loc-m3': 'idle_unload_min' }[t.id], tk = $('#loc-mtick'); try { await post('/locate/settings', { [k]: +t.value }); tk.textContent = 'Saved'; tk.className = 'loc-tick ok'; } catch (er) { tk.textContent = cap(er.message); tk.className = 'loc-tick bad'; } return; }
      if (t.closest('#loc-trade') && !['loc-md', 'loc-py'].includes(t.id)) {
        if (t.name === 'loc-lab') $('.loc-cust', host).hidden = t.value !== 'custom';
        if (t.name === 'loc-ev') $('#loc-evc').disabled = t.value !== 'c';
        estimate();
        if (t.name === 'loc-lab' && t.value === 'custom' && !$$('[data-loc-g]', host).some((x) => x.checked) && !$('#loc-phr').value.trim()) { setTick(t, false, 'Tick at least one group or type your own words; nothing is saved until then.'); return; }
        saveTrade(t);
      }
    });
    host.addEventListener('input', (e) => { if (e.target.closest('#loc-trade') && (e.target.id === 'loc-evc' || e.target.id === 'loc-phr')) estimate(); });
    host.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.id === 'loc-hadd') { const rows = $('#loc-hrows'); if ($$('.loc-hr', rows).length >= 8) { $('#loc-htick').textContent = 'At most 8 ranges. Take one out first.'; $('#loc-htick').className = 'loc-tick bad'; return; } rows.insertAdjacentHTML('beforeend', hourRow({ from: '22:00', to: '07:00', days: 'all' })); const f = $('.loc-hr:last-child [data-h=from]', rows); if (f) f.focus(); saveHours(); return; }
      if (b.dataset.hrm !== undefined) { const r = b.closest('.loc-hr'), next = r.nextElementSibling || r.previousElementSibling; r.remove(); const f = next ? $('[data-hrm]', next) : $('#loc-hadd'); if (f) f.focus(); saveHours(); return; }
      if (b.id === 'loc-mdsave') { const tk = $('#loc-mdtick'); try { const r = await post('/locate/settings', { model_dir: $('#loc-md').value.trim(), worker_python: $('#loc-py').value.trim() }); ST.set = r.settings; tk.textContent = 'Saved. Checking the files (about a minute)...'; tk.className = 'loc-tick ok'; } catch (er) { tk.textContent = cap(er.message); tk.className = 'loc-tick bad'; } return; }
      if (b.id === 'loc-rref') {
        if (b.dataset.busy) return;
        b.dataset.busy = '1'; b.disabled = true;
        const tk = $('#loc-rreftick'), pidv = ST.proj || null;
        try {
          const r = await post('/locate/report/refresh', pidv ? { project_id: pidv } : {});
          if (tk) { tk.textContent = r.note || (r.files_written ? `Refreshed (${r.files_written} new report file${r.files_written === 1 ? '' : 's'}).` : 'Reports already hold the latest object results.'); tk.className = 'loc-tick ok'; }
        } catch (er) { if (tk) { tk.textContent = cap(er.message); tk.className = 'loc-tick bad'; } refusal(er, () => b.click()); }
        finally { delete b.dataset.busy; if (!S.ro) b.disabled = false; }
        return;
      }
      if (b.id === 'loc-rean') {
        const m = $('#loc-reanm');
        try {
          const r = await post('/locate/run', { project_id: ST.proj, reanalyze: true });
          if (!r.other_settings) { m.textContent = `All ${r.clips} clips already match these settings. Nothing to re-analyze.`; return; }
          m.innerHTML = `${esc(r.other_settings)} of ${esc(r.clips)} clips were analyzed with other settings. Re-analyzing them is about ${esc(r.hours)} h of work. <button type="button" class="btn pri" id="loc-reango">Re-analyze ${esc(r.other_settings)} clips</button>`;
        } catch (er) { m.textContent = cap(er.message); }
        return;
      }
      if (b.id === 'loc-reango') {
        if (b.dataset.busy) return;
        b.dataset.busy = '1'; b.disabled = true;
        const m = $('#loc-reanm');
        try {
          const r = await post('/locate/run', { project_id: ST.proj, reanalyze: true, confirm: true });
          m.textContent = `Started ${r.started} clips. Each takes over from its old result once it has looked at as many frames.`; kick(500);
        } catch (er) {
          delete b.dataset.busy; if (!S.ro) b.disabled = false;
          if (needsSetupErr(er)) askMsg(er.message, 'Set it up and start', () => start({ project_id: ST.proj }, { consent: false }));
          else m.textContent = cap(er.message);
        }
      }
    });
  }
  if (typeof VIEWS !== 'undefined') VIEWS.objects = viewObjects;

  window.DITLocate = { cardRow, listChips, selButton, drawerSection, afterDrawer, player, goHtml, findInput, mountProject, state: () => ST, refresh: () => kick(50), view };
  kick(1500);
})();
