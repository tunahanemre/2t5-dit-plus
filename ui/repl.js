'use strict';
/* Role and replication bar. Separate file on purpose: it polls /api/repl/link by itself and touches nothing in app.js.
   No native dialogs: the confirmation is an inline sheet. Promotion is one deliberate button on the standby's own address. */
(() => {
  const q = (s) => document.querySelector(s);
  const bar = q('#linkbar'), role = q('#lrole'), text = q('#ltext'), btn = q('#lbtn'), sheet = q('#lsheet');
  let L = null, plan = null, busy = false, open = false;
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const call = async (path, body) => {
    const r = await fetch('/api/repl' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.error || r.statusText);
    return j;
  };
  const NAMES = { primary: 'PRIMARY', standby: 'STANDBY', fenced: 'FENCED', unconfigured: 'NO ROLE' };
  const stat = q('#stat'), statT = q('#stat-t'), cbt = q('#cbtext');
  /* [tone, short header words, banner line or '' (the banner shows only when something is wrong)] */
  function headline() {
    if (!L) return ['', 'Checking', '', ''];
    const peer = L.peer || 'The other Mac';
    if (L.role === 'node') {
      if (L.state === 'single') return ['', 'This Mac only', '', ''];          /* no other Mac set up: neutral, never a warning */
      if (L.tone === 'ok') return ['ok', 'Both Macs linked', '', 'ok'];
      if (L.state === 'catching_up') return ['warn', 'Syncing', L.text, 'calm'];
      if (/not running on this Mac/i.test(L.text || '')) return ['bad', 'Not syncing', L.text, 'bad'];
      if (L.state === 'starting') return ['warn', 'Looking for the other Mac', '', 'calm'];
      return ['warn', 'Other Mac away', peer + ' is away. Offload continues here, and the two Macs catch up when it returns.', 'calm'];
    }
    if (L.role === 'fenced') return ['bad', 'Needs attention', L.text || 'This machine was superseded.', 'bad'];
    if (L.role === 'unconfigured') return ['bad', 'No role', L.text || 'This machine has no role yet.', 'bad'];
    if (L.role === 'standby') return ['', 'Standby', '', 'calm'];
    if (/^Linked/i.test(L.text || '')) return ['ok', 'Both Macs linked', '', 'ok'];
    return ['', 'Primary only', /offline|lost|away|cannot/i.test(L.text || '') ? 'The other Mac is away. Offload continues here.' : '', 'calm'];
  }
  function chrome() {
    const [tone, words, line, kind] = headline();
    stat.className = 'stat ' + tone; statT.textContent = words; stat.setAttribute('aria-label', 'Connection: ' + words);
    const down = window.S && S.down;
    cbt.textContent = line; bar.hidden = !line || down;
    bar.className = 'cbar linkbar ' + (L && L.role === 'node' ? 'node ' + (L.tone || 'bad') : (L ? (L.role === 'unconfigured' ? 'norole' : L.role) : '')) + ' ' + (kind === 'bad' ? 'bad' : kind === 'calm' ? 'calm' : '');
  }
  window.__banner = chrome;
  /* dual-active node: the bar has THREE states (synced / catching up / not syncing) and a home-copy note; no promote button, nobody is "the primary" */
  function paintNode() {
    role.textContent = L.state === 'single' ? 'THIS MAC ONLY' : L.tone === 'ok' ? 'SYNCED' : L.tone === 'warn' ? 'CATCHING UP' : 'NOT SYNCING';
    role.className = 'chip ' + (L.state === 'single' ? '' : (L.tone || 'bad'));
    const home = L.home ? ' · Spare copy of the database: ' + (L.home.last_at ? new Date(L.home.last_at * 1000).toTimeString().slice(0, 5) : 'not yet') + (L.home.error ? ' (' + L.home.error + ')' : '') : '';
    text.textContent = (L.text || '') + home;
    btn.hidden = true; if (!open) sheet.hidden = true;
  }
  function paint() {
    if (!L) return;
    if (L.role === 'node') { paintNode(); return chrome(); }
    const r = L.role || 'unconfigured';
    role.textContent = NAMES[r] || r; role.className = 'chip ' + (r === 'primary' ? 'ok' : r === 'standby' ? '' : 'bad');
    text.textContent = L.text || '';
    const ro = q('#rob');
    if (r === 'standby' && ro) ro.textContent = 'This is the standby. It is read-only while the other Mac is the main one; browse projects, library, reports and disks any time.';
    const standbyOffline = r === 'standby';
    btn.hidden = !(standbyOffline || r === 'fenced') || busy;
    btn.textContent = r === 'fenced' ? 'Re-join as standby...' : 'Promote to primary...';
    btn.className = 'linkbtn';
    if (!open) sheet.hidden = true;
    chrome();
  }
  async function poll() {
    try {
      L = await call('/link');
      if (L.role === 'node') { const r = await fetch('/api/node/link'); if (r.ok) L = await r.json(); }
    } catch (e) { L = L || { role: 'unconfigured', text: 'Cannot reach the server' }; L = { ...L, text: 'Cannot reach the server: ' + e.message }; }
    paint();
  }
  function paintSheet() {
    sheet.hidden = !open;
    if (!open) return;
    const r = L.role;
    if (r === 'fenced') {
      sheet.innerHTML = `<div><b>Re-join as standby.</b> This machine was superseded (${esc((L.fenced_by || {}).reason || '')}, epoch ${esc((L.fenced_by || {}).epoch)}). Its database is archived (renamed, never deleted) and it starts again as a standby that copies the new primary. Anything offloaded here after the other machine took over is NOT merged; it stays in the archived database.</div>
      <div class="row"><button class="btn dng" id="lgo">Re-join as standby</button><button class="btn ghost" id="lcancel">Cancel</button></div><div class="muted" id="lerr"></div>`;
    } else if (plan) {
      sheet.innerHTML = `<div><b>${esc(plan.button || 'Promote')}</b></div><div>${esc(plan.text || plan.why || '')}</div>
      <div class="muted">Replicated up to change ${esc(plan.applied_seq)}${plan.behind ? ' (' + esc(plan.behind) + ' newer changes were not received)' : ''}. Only one machine may be primary at a time: after this, the other Mac is told to stay out of offloads whenever it is reachable.</div>
      ${plan.needs_attest ? '<label><input type="checkbox" id="lattest"> The other Mac is switched off or lost. I understand that if it is still running unseen, both would offload until they can talk to each other.</label>' : ''}
      <div class="row"><button class="btn dng" id="lgo" ${plan.allowed ? '' : 'disabled'}>${esc(plan.button || 'Promote')}</button><button class="btn ghost" id="lcancel">Cancel</button></div><div class="muted" id="lerr"></div>`;
    } else sheet.innerHTML = '<div class="muted">Checking the other Mac...</div>';
  }
  stat.addEventListener('click', () => { chrome(); });
  btn.addEventListener('click', async () => {
    open = !open; plan = null; paintSheet();
    if (open && L.role === 'standby') { try { plan = await call('/promote-plan'); } catch (e) { plan = { allowed: false, why: e.message }; } paintSheet(); }
  });
  sheet.addEventListener('click', async (e) => {
    const id = e.target.id;
    if (id === 'lcancel') { open = false; return paintSheet(); }
    if (id !== 'lgo') return;
    const err = q('#lerr'); err.textContent = '';
    try {
      busy = true; e.target.disabled = true;
      if (L.role === 'fenced') await call('/rejoin', { confirm: 'REJOIN' });
      else {
        const at = q('#lattest');
        if (plan.needs_attest && !(at && at.checked)) throw new Error('Tick the box to confirm the other Mac is lost.');
        await call('/promote', { confirm: 'PROMOTE', attest_lost: !!(at && at.checked), take_over: plan.mode === 'take_over' });
      }
      sheet.innerHTML = '<div><b>Restarting in the new role...</b></div>'; text.textContent = 'Restarting...';
      const want = L.role === 'fenced' ? 'standby' : 'primary';
      for (let i = 0; i < 60; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        try { const h = await (await fetch('/api/health')).json(); if (h.ok && h.role === want && h.live === (want === 'primary')) { location.reload(); return; } } catch (x) {}
      }
      err.textContent = 'Not back yet; reload the page in a moment.';
    } catch (x) { busy = false; if (err) err.textContent = x.message; const g = q('#lgo'); if (g) g.disabled = false; }
  });
  /* hidden tab: no polling; Power saver: every 10 s instead of 3; coming back polls at once */
  let pt = 0;
  const every = () => (document.hidden ? 0 : document.documentElement.classList.contains('powersaver') ? 10000 : 3000);
  const next = () => { clearTimeout(pt); const ms = every(); if (ms) pt = setTimeout(async () => { await poll(); next(); }, ms); };
  document.addEventListener('visibilitychange', () => { if (document.hidden) clearTimeout(pt); else { poll(); next(); } });
  poll(); next();
})();
