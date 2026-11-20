'use strict';
/* 2T5 DIT+ phone page /m (companion phase 1: shell and Live, READ-ONLY). Four tabs: Live (built), Clips and Reports (honest empty states until their phases), More.
   One shared live stream (/api/live/stream?hz=1), the alert bell is alerts.js unchanged, the markup of the live numbers is live-render.js (shared with the desktop page).
   Rules this file follows (031, 033, 035 to 037): a tab switch never navigates (pointerdown selects, pages stay in the DOM, each keeps its scroll); a repaint
   happens only when the payload signature changed; no frame for 5 s = "Live link lost. Reconnecting..." with the numbers dimmed; a live rate or time left older than 10 s and every
   number older than 90 s show an em dash (never the old number, never 0); the shell never claims "safe" for a stale frame. No POST anywhere (m-shim.js refuses it).
   Test hooks: window.__mlive.feed(frame, {ageSec}) paints a fixture and freezes the stream; window.MApp.select(tab). */
(() => {
  const LR = window.LiveRender, PH = LR.PH;
  /* Clips and Reports are built in phase 3: until then their tabs are hidden (no tab that leads to "not on the phone yet"). Set a flag to true to show one; the pages and code stay ready. */
  const FLAGS = { clips: false, reports: false };
  const TABS = ['live', 'clips', 'reports', 'more'].filter((t) => FLAGS[t] !== false);
  TABS.forEach((t) => { const b = document.getElementById('t-' + t); if (b) b.hidden = false; });
  const LS_LAST = 'dit-m-last', LS_SEC = 'dit-m-sec-open', SS_BOOT = 'dit-m-booted', LS_TAB = 'dit-m-tab';
  const jget = (k, d) => { try { const v = JSON.parse(localStorage.getItem(k) || ''); return v == null ? d : v; } catch (e) { return d; } };
  const jset = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
  const M = { tab: 'live', last: null, lastAt: 0, es: null, gotFrame: false, esErr: false, t0: Date.now(), sig: '', scroll: {}, open: Object.assign({ phases: false, disks: false }, jget(LS_SEC, {})), openFin: new Set(),
    seenAt: new Map(), frozen: false, connects: 0, lastConnect: 0, linkSeen: '', savedAt: 0, bucket: 0, raf: 0 };
  const L = { dash: '—', ro: true, roNote: 'Open DIT+ on the Mac to retry the MHL.', eta: 'about', labels: { eta: 'Time left' } };
  const say = (id, text) => { const e = document.getElementById(id); if (e) e.textContent = text; };
  const age = () => (M.lastAt ? (Date.now() - M.lastAt) / 1000 : Infinity);
  /* connecting (nothing yet, under 5 s) · live (a frame in the last 5 s) · lost (anything else) */
  function link() {
    if (M.frozen) return age() > 5 ? 'lost' : 'live';
    if (!M.gotFrame) return M.esErr || Date.now() - M.t0 > 5000 ? 'lost' : 'connecting';
    return age() > 5 ? 'lost' : 'live';
  }
  const bucket = () => { const a = age(); return a > 90 ? 2 : a > 10 ? 1 : 0; };
  const ago = (s) => (s === Infinity ? 'a while' : s < 90 ? Math.round(s) + ' s' : s < 5400 ? Math.round(s / 60) + ' min' : (s / 3600).toFixed(1) + ' h');

  /* ---------- the Live tab ---------- */
  const opt = () => Object.assign({ age: age() === Infinity ? 1e9 : age() }, L);
  function disclosure(id, label, summary, body) {
    const o = !!M.open[id];
    return `<div class="msec"><button type="button" class="msecb" data-sec="${id}" aria-expanded="${o}" aria-controls="sec-${id}"><span class="msl">${label}</span><span class="mss">${esc(summary)}</span><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button><div class="msecbody" id="sec-${id}"${o ? '' : ' hidden'}>${body}</div></div>`;
  }
  function jobPanel(j, o, withVerdict) {
    const all = o.age > 90, ph = (j.phases || []).filter((p) => p.state !== 'skipped').map((p) => PH[p.key] + ' ' + (all ? '—' : LR.pct(p.frac) + '%')).join(', ');
    const dks = j.disks || [];
    return `<section class="panel lv mjob ${j.verdict ? (j.verdict.kind === 'safe' ? 'fin-ok' : 'fin-bad') : ''}" data-job="${j.job_id}">${withVerdict ? LR.verdictHtml(j, o) : ''}
      <div class="lvh"><h3><span class="mjn" title="${esc(j.card || 'Job ' + j.job_id)}">${esc(j.card || 'Job ' + j.job_id)}</span><span class="chip">${esc(PH[j.phase] || j.phase || '')}</span>${j.paused ? '<span class="chip warn">paused</span>' : ''}</h3></div>
      ${LR.tilesHtml(j, o)}<div class="muteline">${LR.muteHtml(j, o)}</div>
      ${disclosure('phases', 'Phases', ph || 'none', `<div class="phases">${LR.phasesHtml(j, o)}</div>`)}
      ${dks.length ? disclosure('disks', 'Disks', dks.length + (dks.length === 1 ? ' disk' : ' disks'), `<div class="dks">${dks.map((d) => LR.diskHtml(d, j.dests, o)).join('')}</div>`) : ''}</section>`;
  }
  function skeleton() {
    const j = { job_id: 0, card: ' ', phase: '', overall: 0, eta: null, elapsed: 0, mbs_now: 0, bytes: { done: 0, total: 0 }, files: { done: 0, total: 0 }, phases: [], disks: [] };
    return `<section class="panel lv mjob mskel" aria-hidden="true"><div class="lvh"><h3><span class="mjn">&nbsp;</span></h3></div>${LR.tilesHtml(j, Object.assign({}, L, { age: 0 }))}<div class="muteline">&nbsp;</div></section>`;
  }
  function paintLive() {
    const host = $('#mlive'); if (!host) return;
    const st = link();
    if (!M.last) { host.className = ''; host.innerHTML = st === 'lost' ? '<div class="list-empty"><b>Cannot reach the Mac.</b><span class="muted small">It will show here as soon as the link is back.</span></div>' : skeleton(); return; }
    const d = M.last, o = opt(), run = d.jobs || [], fin = (d.finished || []).slice(0, 3), q = d.queue || [];
    const bad = fin.filter((f) => f.verdict && f.verdict.kind !== 'safe' || f.state === 'mhl_error');
    host.className = st === 'live' ? '' : 'stale';
    host.innerHTML = `${PP.st && PP.st.paired ? '<button type="button" class="linkbtn jump" data-jump="mctl">Jump to controls</button>' : ''}${bad.map((f) => `<section class="mbanner">${LR.verdictHtml(f, o)}<div class="small muted mbn">${esc(f.card || 'Job ' + f.job_id)}</div></section>`).join('')}
      ${d.peer ? `<h2 class="sec">Running now${M_STATE.raw && M_STATE.raw.link && M_STATE.raw.link.node ? ' · ' + esc(M_STATE.raw.link.node) : ''}</h2>` : ''}
      ${run.length ? run.map((j) => jobPanel(j, o, true)).join('') : '<div class="muted mempty" id="idle">No offload running.</div>'}
      ${LR.needsHtml((d.needs || []).filter((n) => !(d.finished || []).some((f) => f.job_id === n.id && f.state === 'mhl_error')), o)}
      ${LR.queueHtml(q)}
      ${fin.length ? `<h2 class="sec">Just finished</h2>${fin.map((j) => { if (!M.seenAt.has(j.job_id)) M.seenAt.set(j.job_id, Date.now()); const op = M.openFin.has(j.job_id); return LR.finLineHtml(j, { ro: true, ago: KIT.ago(new Date(M.seenAt.get(j.job_id)).toISOString()), open: op, body: op ? jobPanel(j, o, false) : '' }); }).join('')}` : ''}
      ${d.peer ? LR.peerHtml(d.peer, { down: st !== 'live' }) : ''}`;
  }
  function schedule() { if (!M.raf) M.raf = requestAnimationFrame(() => { M.raf = 0; paintLive(); }); }
  /* repaint only when the payload, the link state or the age bucket changed (the open disclosures are kept in M.open and applied on paint) */
  function signature() { return JSON.stringify(Object.assign({}, M.last || {}, { t: 0 })) + '|' + link() + '|' + bucket() + '|' + [...M.openFin].join(','); }
  function repaintIfChanged() { const s = signature(); if (s === M.sig) return; M.sig = s; schedule(); }

  /* ---------- the stream ---------- */
  function boot() { if (document.documentElement.classList.contains('first-load')) document.documentElement.classList.remove('first-load'); try { sessionStorage.setItem(SS_BOOT, '1'); } catch (e) {} }
  function connect() {
    if (M.frozen) return;
    if (M.es) { M.es.close(); M.es = null; }
    if (document.hidden) return;
    M.connects++; M.lastConnect = Date.now();
    if (typeof EventSource === 'undefined') { M.esErr = true; return; }          /* no push stream in this browser: the page says the live link is down instead of throwing */
    M.es = new EventSource('/api/live/stream?hz=1');
    M.es.onmessage = (e) => {
      try {
        const d = JSON.parse(e.data); M.last = d; M.lastAt = Date.now(); M.gotFrame = true; M.esErr = false; boot();
        if (Date.now() - M.savedAt > 5000) { M.savedAt = Date.now(); jset(LS_LAST, { at: M.lastAt, frame: d }); }
        repaintIfChanged();
      } catch (_) {}
    };
    M.es.onerror = () => { M.esErr = true; tick(); };
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { if (M.es) { M.es.close(); M.es = null; } return; }
    connect(); poll(); tick();
  });
  addEventListener('pageshow', (e) => { if (e.persisted) { connect(); poll(); } });

  /* ---------- header status, link notice, once a second ---------- */
  function tick() {
    const st = link(), a = age(), dot = $('#stat'), bar = $('#mlink');
    const word = st === 'live' ? 'Live' : st === 'connecting' ? 'Connecting' : 'Live link lost';
    const lab = st === 'live' ? `Connected. Mac seen ${a < 3 ? 'just now' : ago(a) + ' ago'}` : st === 'connecting' ? 'Connecting to the Mac' : `Live link lost. Last seen ${a === Infinity ? 'a while' : ago(a)} ago`;
    dot.className = 'stat ' + (st === 'live' ? 'ok' : st === 'connecting' ? 'warn' : 'bad'); if (dot.dataset.lab !== word) { dot.dataset.lab = word; dot.title = lab; dot.setAttribute('aria-label', 'Connection status: ' + word); }
    bar.hidden = st === 'live';
    if (st !== 'live') {
      bar.innerHTML = `<div class="mlk ${st === 'lost' ? 'bad' : 'calm'}">${st === 'lost' ? `Live link lost. Reconnecting...${M.lastAt ? ` Showing what it said <span id="mlink-age">${esc(ago(a))}</span> ago.` : ''}` : 'Connecting...'}</div>`;
    }
    const stp = $('#stp'); if (!stp.hidden) stpFill();
    if (word !== M.linkSeen) { M.linkSeen = word; paintCtl(); if (st === 'lost') say('say-assertive', 'Live link lost. Reconnecting.'); else if (st === 'live' && M.gotFrame) say('say-polite', 'Live link restored.'); }
    /* a connection that went quiet (a suspended iOS app does not always report an error): open a fresh one every 8 s while no frame arrives */
    if (!M.frozen && !document.hidden && a > 8 && Date.now() - M.lastConnect > 8000) connect();
    repaintIfChanged();
  }
  setInterval(tick, 1000);
  setInterval(() => { if (!document.hidden) poll(); }, 5000);
  function stpFill() {
    const st = link(), a = age(), s = (M_STATE.raw || {});
    $('#stp').innerHTML = `<div><b>${st === 'live' ? 'Connected' : st === 'connecting' ? 'Connecting' : 'Live link lost'}</b></div><div class="muted small">Mac seen ${a === Infinity ? 'never' : a < 3 ? 'just now' : ago(a) + ' ago'}</div><div class="muted small">${esc(roleName(s.role))}${s.version ? ' · v' + esc(s.version) : ''}</div><div class="muted small">${PP.st && PP.st.paired ? 'Paired: ' + esc(PP.st.device) : 'Read-only until paired'}</div>`;
  }
  $('#stat').addEventListener('click', () => { const p = $('#stp'), open = p.hidden; p.hidden = !open; $('#stat').setAttribute('aria-expanded', String(open)); if (open) stpFill(); });
  document.addEventListener('keydown', (e) => { const p = $('#stp'); if (e.key === 'Escape' && !p.hidden) { p.hidden = true; $('#stat').setAttribute('aria-expanded', 'false'); $('#stat').focus(); } });
  document.addEventListener('pointerdown', (e) => { const p = $('#stp'); if (!p.hidden && !e.target.closest('#stp, #stat')) { p.hidden = true; $('#stat').setAttribute('aria-expanded', 'false'); } });

  /* ---------- project chip and the other tabs (from /api/state) ---------- */
  const isLan = () => location.protocol === 'http:' && !/\.ts\.net$|^100\./.test(location.hostname);
  const roleName = (r) => ({ primary: 'Primary Mac', standby: 'Standby Mac', fenced: 'Fenced Mac', unconfigured: 'No role' }[r] || 'This Mac');
  const empty = (title, line) => `<div class="list-empty"><b>${esc(title)}</b><span class="muted small">${esc(line)}</span></div>`;
  function paintState() {
    const s = M_STATE.raw; if (!s) return;
    const nm = s.project ? s.project.name : '', m = /^(\d{4}-\d{2}-)(.+)$/.exec(nm), dn = s.day ? 'D' + String(s.day.n).padStart(2, '0') : '';
    const p = $('#proj'); p.innerHTML = !s.project ? 'No project' : (m ? esc(m[2]) : esc(nm)) + (dn ? ' · ' + esc(dn) : ''); p.title = s.project ? nm + (dn ? ' · ' + dn : '') : 'No project'; p.className = 'chip ' + (s.project ? '' : 'warn');
    $('#mclips').innerHTML = empty('Clips are not on the phone yet.', 'Open DIT+ on the Mac for the clip list.');
    $('#mreports').innerHTML = empty('Reports are not on the phone yet.', 'Open DIT+ on the Mac for the day reports.');
    $('#mmore').innerHTML = `<h2 class="sec">This Mac</h2><div class="panel mlist">
      <div class="mrow"><span>Project</span><b>${esc(nm || 'none')}${dn ? ' · ' + esc(dn) : ''}</b></div>
      ${s.link && s.link.node ? `<div class="mrow"><span>Name</span><b>${esc(s.link.node)}</b></div>` : ''}
      <div class="mrow"><span>Role</span><b>${esc(roleName(s.role))}</b></div>
      <div class="mrow"><span>Version</span><b>${esc(s.version || '')}</b></div>
      <div class="mrow"><span>Address</span><b class="mono">${esc(location.host)}</b></div></div>
      ${s.link && s.link.mode === 'node' ? `<h2 class="sec">The other Mac</h2><div class="panel mlist"><div class="mrow"><span>Link</span><b>${esc(s.link.state === 'synced' ? 'Synced' : s.link.state === 'not_syncing' ? 'Not syncing' : (s.link.state || ''))}</b></div>
        ${s.link.reason ? `<p class="mp muted">${esc(s.link.reason)}</p>` : ''}</div>` : ''}
      <h2 class="sec">This phone</h2><div class="panel" id="mphone"></div>
      <h2 class="sec">Removed from the list</h2><div class="panel" id="mremoved"></div>
      <h2 class="sec">How to connect</h2><div class="panel"><ol class="mp mol">
        <li>Add this page to the Home Screen: in Safari tap Share, then Add to Home Screen. The icon is named <b>${isLan() ? '2T5 DIT+ LAN' : '2T5 DIT+'}</b>.</li>
        <li>${isLan() ? 'This is the <b>local network</b> icon. Put the phone on the same Wi-Fi as the Mac, or on the phone\'s own hotspot with the Mac joined. It needs no internet. If iPhone asks to find devices on the local network, tap Allow.' : 'This is the <b>Tailscale</b> icon. Sign in to Tailscale on the phone with the same account as the Mac. It works anywhere there is internet, on the same Wi-Fi or not.'}</li>
        <li>Each icon is paired on its own: on the Mac open Setup, Phone, press Pair a phone, and type the code here under This phone. The code works once, for 5 minutes.</li>
        <li>Remote actions must be on in Setup, Phone, or the phone can only watch.</li>
        <li>If the Mac does not answer: check the Mac is awake and DIT+ is open, then the Wi-Fi or Tailscale on the phone.</li></ol></div>`;
    paintPhone(); pollRemoved();
  }

  /* ---------- pairing and controls ----------
     The phone acts only when it is PAIRED (a code from the Mac, Setup, Phone) and the Mac's "Remote actions" switch is on. Controls are PCtl (ui/pctl.js), shared with the desktop page; the rules are the Mac's.
     No control works while the live link is lost: the numbers are dimmed and the buttons say why. */
  const PP = { st: null, err: '', busy: false };
  async function pollPhone() {
    try { PP.st = await api('/phone/status'); PP.err = ''; } catch (e) { PP.err = e.message; }
    paintCtl(); if (M.tab === 'more') { paintPhone(); pollRemoved(); }
  }
  function ctlCan() {
    const s = PP.st;
    if (!s) return { ok: false, why: 'Reading the Mac...' };
    if (!s.paired) return { ok: false, why: 'Pair this phone first (More, This phone).' };
    if (!s.remote_actions) return { ok: false, why: "'Remote actions' is off on the Mac (Setup, Phone). Switch it on there." };
    if (!s.primary) return { ok: false, why: 'This Mac is not the primary: it starts and stops nothing.' };
    if (link() !== 'live') return { ok: false, why: 'The live link is lost. Controls come back when it does.' };
    return { ok: true, why: '' };
  }
  let ctlMounted = false;
  function paintCtl() {
    { const c = ctlCan(); L.ro = !c.ok; L.roNote = c.why; }
    const host = $('#mctl'); if (!host) return;
    if (!PP.st || !PP.st.paired) {
      ctlMounted = false;
      host.innerHTML = `<h2 class="sec">Controls</h2><div class="panel"><p class="mp">${PP.st ? 'This phone is not paired, so it can only watch.' : 'Reading the Mac...'} <button type="button" class="linkbtn" data-goto="more">Pair this phone</button></p></div>`;
      return;
    }
    if (!ctlMounted) { ctlMounted = true; host.innerHTML = ''; PCtl.mount(host, { get: (p) => api(p), act: (slot, verb, args, rid) => api('/mac/' + slot + '/act', Object.assign({ verb }, args), rid), can: ctlCan,
      picker: true, say: (t) => toast(t, 4000), undo: (t, fn) => undoToast(t, fn) }); }
    else PCtl.repaint();
  }
  function paintPhone() {
    const host = $('#mphone'); if (!host) return;
    const s = PP.st, dev = (() => { try { return localStorage.getItem('dit-m-name') || ''; } catch (e) { return ''; } })();
    if (!s) { host.innerHTML = `<p class="mp muted">${esc(PP.err || 'Reading the Mac...')}</p>`; return; }
    if (host.dataset.sig === JSON.stringify([s.paired, s.device, s.remote_actions, s.lan, PP.busy, PP.err])) return;
    host.dataset.sig = JSON.stringify([s.paired, s.device, s.remote_actions, s.lan, PP.busy, PP.err]);
    if (s.paired) {
      host.innerHTML = `<p class="mp"><b>Paired as ${esc(s.device)}.</b> ${s.remote_actions ? 'This phone can start, stop and eject.' : "It can watch only: 'Remote actions' is off on the Mac."}</p>
        <div class="row" style="margin-top:12px"><button type="button" class="btn pc-btn" id="m-forget">Forget this phone</button></div><div class="note bad" id="m-pmsg" hidden></div>`;
      $('#m-forget').addEventListener('click', forgetPhone);
    } else {
      const pre = (/pair=([A-Za-z0-9-]+)/.exec(location.hash) || [])[1] || '';
      host.innerHTML = `<p class="mp"><b>Read-only.</b> On the Mac open Setup, Phone and press Pair a phone. Type the code here.</p>
        <label class="mfld"><span>Code</span><input id="m-code" autocomplete="one-time-code" autocapitalize="characters" spellcheck="false" inputmode="text" maxlength="9" placeholder="XXXX-XXXX" aria-describedby="m-hint m-pmsg" value="${esc(pre)}"></label>
        <p class="muted small" id="m-hint">The code is valid for 5 minutes and works once.</p>
        <label class="mfld"><span>Name of this phone</span><input id="m-name" autocomplete="off" maxlength="40" placeholder="My iPhone" value="${esc(dev)}"></label>
        <div class="row" style="margin-top:12px"><button type="button" class="btn pri pc-btn" id="m-pair">Pair this phone</button></div><div class="note bad" id="m-pmsg" role="alert" hidden></div>`;
      $('#m-code').addEventListener('input', (e) => { e.target.value = e.target.value.toUpperCase(); });
      $('#m-pair').addEventListener('click', pairPhone);
    }
  }
  async function pairPhone() {
    const msg = $('#m-pmsg'), code = $('#m-code').value.trim(), name = $('#m-name').value.trim();
    const fail = (t) => { msg.hidden = false; msg.textContent = t; $('#m-code').setAttribute('aria-invalid', 'true'); $('#m-code').focus(); };
    if (!code) { fail('Type the code from the Mac.'); return; }
    PP.busy = true; $('#m-pair').setAttribute('aria-disabled', 'true');
    try {
      const r = await api('/phone/pair', { code, name: name || 'iPhone' });
      MTOK.set(r.token); try { localStorage.setItem('dit-m-name', name); } catch (e) {}
      $('#mphone').dataset.sig = ''; ctlMounted = false; toast('Paired. The controls are on the Live tab.', 4000);
      PP.busy = false; await pollPhone(); select('live');
    } catch (e) {
      PP.busy = false; $('#m-pair').removeAttribute('aria-disabled');
      const t = e.message || '';
      fail(/Cannot reach|No answer/.test(t) ? 'Cannot reach the Mac. Check the Wi-Fi or Tailscale, then try again.' : /locked/.test(t) ? 'This code was locked by wrong tries. Ask for a new code on the Mac.' : /expired/.test(t) ? 'This code has expired. Ask for a new one on the Mac.' : /no pairing/.test(t) ? 'The Mac is not waiting for a code. Press Pair a phone on the Mac first.' : /wrong code|too many/.test(t) ? t : 'The Mac did not accept the code. ' + t);
    }
  }
  async function forgetPhone() {
    try { await api('/phone/forget', {}); } catch (e) { /* already unpaired on the Mac: the token is dropped either way */ }
    MTOK.set(''); $('#mphone').dataset.sig = ''; ctlMounted = false; await pollPhone(); toast('This phone was forgotten.');
  }
  /* picking ONE Mac that is not this one shows only that Mac: the live panels above are this Mac's, so they step aside */
  document.addEventListener('pc-paint', (e) => { const me = (e.detail.macs.find((m) => m.this) || {}).slot, p = e.detail.pick, live = $('#mlive'); if (live) live.hidden = p !== 'all' && String(me) !== p; });
  document.addEventListener('click', (e) => { const g = e.target.closest && e.target.closest('[data-goto]'); if (g) select(g.dataset.goto); const j = e.target.closest && e.target.closest('[data-jump]'); if (j) { const n = document.getElementById(j.dataset.jump); if (n) { n.scrollIntoView({ block: 'start' }); const h = n.querySelector('h2'); if (h) { h.tabIndex = -1; h.focus(); } } } });
  /* "Undo" after Remove from list: a message that can be tapped for 8 s (the server allows 5 minutes: the rest lives in More, Removed from the list) */
  let utimer = 0;
  function undoToast(text, fn) {
    const t = $('#utoast'), b = $('#utoast-b'); $('#utoast-t').textContent = text; t.hidden = false; requestAnimationFrame(() => t.classList.add('on'));
    const hide = () => { t.classList.remove('on'); setTimeout(() => { t.hidden = true; }, 220); clearTimeout(utimer); };
    b.onclick = async () => { hide(); try { await fn(); toast('Back on the list.', 4000); } catch (e) { toast(e.message, 5000); } };
    clearTimeout(utimer); utimer = setTimeout(hide, 8000);
  }
  async function pollRemoved() {
    const host = $('#mremoved'); if (!host) return;
    if (!PP.st || !PP.st.paired) { host.innerHTML = '<p class="mp muted">Pair this phone to see the jobs it removed.</p>'; return; }
    let r; try { r = await api('/phone/hidden'); } catch (e) { host.innerHTML = `<p class="mp muted">${esc(e.message)}</p>`; return; }
    const me = (PCtl.state().macs.find((m) => m.this) || {}).slot || 0;
    host.innerHTML = r.jobs.length ? `<div role="list">${r.jobs.map((j) => `<div class="mrow" role="listitem"><span>${esc(j.card)}</span>${j.undo_ok ? `<button type="button" class="btn pc-btn" data-undo="${j.job}" aria-label="Bring back ${esc(j.card)}">Undo</button>` : '<span class="muted small">Bring it back on the Mac</span>'}</div>`).join('')}</div>` : '<p class="mp muted">Nothing removed. A job you remove from the list can be brought back here for 5 minutes, later on the Mac.</p>';
    host.querySelectorAll('[data-undo]').forEach((b) => b.addEventListener('click', async () => { try { await api('/mac/' + me + '/act', { verb: 'undismiss', job: +b.dataset.undo }, 'u' + Math.random().toString(16).slice(2, 12) + Date.now().toString(16)); toast('Back on the list.', 4000); PCtl.refresh(); pollRemoved(); } catch (e) { toast(e.message, 5000); } }));
  }
  /* the Retry MHL button of the verdict banner is the same action as the Retry in the controls: it opens the same confirm sheet */
  document.addEventListener('click', (e) => {
    const r = e.target.closest && e.target.closest('[data-live-retry]'); if (!r) return;
    const id = +r.dataset.liveRetry, me = (PCtl.state().macs.find((m) => m.this) || {}).slot;
    if (me === undefined || !ctlCan().ok) return;
    const j = ((PCtl.state().by[me] || {}).jobs || []).find((x) => x.id === id) || { id, card: 'job ' + id };
    PCtl.sheet('retry', me, j);
  });
  setInterval(() => { if (!document.hidden) pollPhone(); }, 5000);
  document.addEventListener('m-state', () => { boot(); paintState(); tick(); });

  /* ---------- tabs: a switch never navigates; each page keeps its scroll ---------- */
  function select(tab, focus) {
    if (!TABS.includes(tab) || tab === M.tab && !focus) return;
    if (tab !== M.tab) {
      M.scroll[M.tab] = window.scrollY;
      $('#p-' + M.tab).hidden = true; $('#p-' + tab).hidden = false; M.tab = tab;
      $$('.mtab').forEach((b) => { const on = b.dataset.tab === tab; b.setAttribute('aria-selected', String(on)); if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current'); b.tabIndex = on ? 0 : -1; });
      window.scrollTo(0, M.scroll[tab] || 0);
      try { history.replaceState(null, '', '#' + tab); localStorage.setItem(LS_TAB, tab); } catch (e) {}
    }
    if (focus) $('#t-' + tab).focus();
  }
  document.addEventListener('pointerdown', (e) => { const b = e.target.closest && e.target.closest('.mtab'); if (b) select(b.dataset.tab); });
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('.mtab'); if (b) { select(b.dataset.tab); return; }
    if (e.target.closest && e.target.closest('#brand, #proj')) { select('more'); return; }
    const sec = e.target.closest && e.target.closest('[data-sec]');
    if (sec) { const id = sec.dataset.sec, o = sec.getAttribute('aria-expanded') !== 'true'; M.open[id] = o; jset(LS_SEC, M.open); sec.setAttribute('aria-expanded', String(o)); const body = document.getElementById('sec-' + id); if (body) body.hidden = !o; return; }
    const t = e.target.closest && e.target.closest('[data-fin-toggle]');
    if (t) { const id = +t.dataset.finToggle; M.openFin.has(id) ? M.openFin.delete(id) : M.openFin.add(id); M.sig = ''; paintLive(); M.sig = signature(); }
  });
  $('#mtabs').addEventListener('keydown', (e) => {
    const i = TABS.indexOf(M.tab), n = e.key === 'ArrowRight' ? (i + 1) % TABS.length : e.key === 'ArrowLeft' ? (i + TABS.length - 1) % TABS.length : e.key === 'Home' ? 0 : e.key === 'End' ? TABS.length - 1 : -1;
    if (n >= 0) { e.preventDefault(); select(TABS[n], true); }
  });
  window.MApp = { poll: pollPhone, select: (t) => select(TABS.includes(t) ? t : (t === 'live' ? 'live' : 'more')), tab: () => M.tab, tabs: () => TABS.slice() };
  window.__mlive = {
    connects: () => M.connects, link, age,
    feed: (d, o) => { M.frozen = true; if (M.es) { M.es.close(); M.es = null; } M.last = d; M.gotFrame = true; M.lastAt = Date.now() - ((o && o.ageSec) || 0) * 1000; boot(); M.sig = ''; paintLive(); M.sig = signature(); tick(); },
  };

  /* ---------- touch hygiene (line 2) ----------
     app.css, brand.css and alerts.css are shared with the desktop page and keep their :hover rules outside a hover media query: on a touch screen a tap would leave a sticky hover.
     On a device that cannot hover those rules are removed from this page's own copy of the sheets (same-origin, so readable). */
  function stripHover() {
    if (!matchMedia('(hover:none)').matches) return;
    let n = 0;
    const strip = (rules) => { for (let i = rules.length - 1; i >= 0; i--) { const r = rules[i]; if (r.selectorText) { if (r.selectorText.includes(':hover')) { r.parentRule ? r.parentRule.deleteRule(i) : r.parentStyleSheet.deleteRule(i); n++; } } else if (r.cssRules && !(r instanceof CSSMediaRule && /hover/.test(r.conditionText || ''))) strip(r.cssRules); } };
    for (const sh of document.styleSheets) { try { strip(sh.cssRules); } catch (e) {} }
    window.__mHoverStripped = n;
  }
  window.addEventListener('load', stripHover);

  /* ---------- start ---------- */
  const st0 = jget(LS_LAST, null);
  if (st0 && st0.frame) { M.last = st0.frame; M.lastAt = st0.at || 0; }                 /* the last-known state is painted at once, dimmed, while the first frame arrives */
  const h = (location.hash || '').slice(1), t0 = TABS.includes(h) ? h : null;
  paintLive(); M.sig = signature();
  if (t0 && t0 !== 'live') select(t0);
  connect(); poll(); pollPhone();
  setTimeout(boot, 4000);
  /* kit round 2 (K-02): the kit service worker, scoped to the PHONE page only (/m/), so the desktop page is never served from a saved copy. ns=1: our pages say no-store but the owner's phone should still show the last page. */
  if ('serviceWorker' in navigator) addEventListener('load', () => { try { navigator.serviceWorker.register('/m/sw.js?ns=1', { scope: '/m/' }).catch(() => {}); } catch (e) {} });
})();
