'use strict';
/* CONTROLS FOR BOTH MACS: Start offload, Stop, Restart, Cancel, Retry, Remove from list, Start over and Eject, for THIS Mac and for the other Mac of the group, one panel.
   Used by the phone page (/m) and by the desktop page (Setup, Phone). The server is the rule: every button shows the reason the Mac gave BEFORE the tap ("Safe" / "Not safe yet: why"),
   every action opens a confirm sheet with Cancel focused (a tap outside, Esc or Cancel does nothing), carries a request id (a double tap acts once) and the answer is waited for, never assumed.
   A Mac that is away shows "away" with NO controls. Never anything that formats, erases or deletes media: this file has no such button.
   Uses esc, KIT (kit.js). The page gives it a transport:  PCtl.mount(host, { get(path) -> json, act(slot, verb, args, rid) -> json (a failed answer throws Error(text)), can() -> {ok, why}, say(text, kind) }).
   Test hooks: window.__pctl.refresh(), .state(). */
const PCtl = (() => {
  const VERBS = {
    start: { label: 'Start offload', title: (j) => `Start offload for ${j.name}?`, body: () => 'The card is copied to the backup drives chosen for this project. Nothing on the card is changed.', go: 'Start offload', done: 'Offload started.' },
    stop: { label: 'Stop', title: (j) => `Stop ${j.card}?`, body: () => 'The copy halts at the end of the file it is on. Files already copied stay. You can restart it.', go: 'Stop', done: 'Stopping at the end of this file.' },
    restart: { label: 'Restart', title: (j) => `Restart ${j.card}?`, body: () => 'Only the files that are not finished are copied again. Verified files are not copied twice.', go: 'Restart', done: 'Restarted.' },
    cancel: { label: 'Cancel job', title: (j) => `Cancel ${j.card}?`, body: () => 'It has copied nothing. Only the job is cancelled; no file on any drive is touched.', go: 'Cancel job', done: 'Cancelled.' },
    retry: { label: 'Retry', title: (j) => `Retry ${j.card}?`, body: () => 'Failed files and a failed MHL are redone. Nothing is written to the card.', go: 'Retry', done: 'Retrying.' },
    dismiss: { label: 'Remove from list', title: (j) => `Remove '${j.card}' from the list?`, body: (j, c) => `It stopped ${c.age_s != null ? ago(c.age_s) : 'a while'} ago. Files on the drives are not touched. You can bring it back for 5 minutes here, later on the Mac.`, go: 'Remove from list', done: 'Removed from the list.' },
    'start-over': { label: 'Start over', title: (j) => `Start ${j.card} over?`, body: () => 'The first attempt stays as it is, marked abandoned, with its files. The card is copied again into a new folder.', go: 'Start over', done: 'Started over.' },
    eject: { label: 'Eject', title: (d) => `Eject '${d.name}'?`, body: (d) => `${(d.notes || []).join(' ')} It will power down so you can unplug it.`, go: 'Eject', done: 'Safe to unplug.' },
  };
  const ago = (s) => (s < 5400 ? Math.max(1, Math.round(s / 60)) + ' min' : (s / 3600).toFixed(1) + ' hours');
  const rid = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID().replace(/-/g, '') : Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join(''));
  let cfg = null, host = null, S = { macs: [], by: {}, err: '', at: 0 }, busy = false, timer = 0;

  async function refresh() {
    if (!cfg) return;
    try {
      const m = await cfg.get('/phone/macs');
      const by = {};
      await Promise.all((m.macs || []).filter((x) => x.this || x.controllable !== false).map(async (x) => { try { by[x.slot] = await cfg.get('/phone/controls?mac=' + x.slot); } catch (e) { by[x.slot] = { error: e.message, jobs: [], drives: [], pending: [] }; } }));
      S = { macs: m.macs || [], by, err: '', at: Date.now() };
    } catch (e) { S.err = e.message || 'Cannot read the controls'; }
    paint();
  }
  const canAct = () => (cfg && cfg.can ? cfg.can() : { ok: true, why: '' });

  function btn(verb, slot, id, enabled, why, extra) {
    const v = VERBS[verb];
    return `<button type="button" class="btn pc-btn ${verb === 'eject' || verb === 'dismiss' ? '' : 'pri'}" data-pc="${verb}" data-slot="${slot}" data-id="${esc(id)}"${enabled ? '' : ' disabled aria-disabled="true"'} title="${esc(enabled ? v.label : (why || ''))}">${esc(v.label)}</button>${extra || ''}`;
  }
  function jobRow(slot, j, ca) {
    const c = j.can || {}, ok = ca.ok, rows = [];
    const show = (verb, key) => { const r = c[key || verb]; if (r && r.ok) rows.push(btn(verb, slot, j.id, ok, ok ? '' : ca.why)); };
    show('stop'); show('restart'); show('cancel'); show('retry'); show('start-over', 'start_over'); show('dismiss');
    let why = '';
    if (!rows.length) {
      const d = c.dismiss; if (d && !d.ok && ['failed', 'cancelled', 'paused', 'queued', 'waiting', 'blocked'].includes(j.state)) why = 'Not yet: ' + d.why;
      else if (c.cancel && !c.cancel.ok && j.state === 'paused') why = c.cancel.why;
    }
    return `<div class="pc-job" data-job="${esc(j.id)}"><div class="pc-h"><b class="pc-n">${esc(j.card)}</b><span class="chip ${j.state === 'running' ? 'ok' : ['failed', 'attention', 'mhl_error', 'one_copy', 'blocked'].includes(j.state) ? 'bad' : 'warn'}">${esc(j.state.replace('_', ' '))}</span></div>${why ? `<div class="muted small pc-why">${esc(why)}</div>` : ''}${rows.length ? `<div class="pc-acts">${rows.join('')}</div>` : ''}</div>`;
  }
  function driveRow(slot, d, ca) {
    const safe = d.ok;
    return `<div class="pc-drive" data-mount="${esc(d.mount)}"><div class="pc-h"><b class="pc-n">${esc(d.name)}</b><span class="chip">${d.kind === 'card' ? 'card' : 'drive'}</span></div>
      <div class="pc-safe ${safe ? 'ok' : 'bad'}" role="status">${safe ? 'Safe to eject' : 'Not safe yet: ' + esc(d.why)}</div>
      <div class="pc-acts">${btn('eject', slot, d.mount, safe && ca.ok, !safe ? 'Not safe yet: ' + d.why : ca.why)}</div></div>`;
  }
  function section(m) {
    const c = S.by[m.slot] || {}, ca = canAct();
    const head = `<h2 class="sec pc-mac">${m.this ? 'This Mac' + (S.macs.length > 1 && m.name ? ' · ' + esc(m.name) : '') : esc(m.name)}</h2>`;
    if (!m.this && (c.away || m.up === false)) return `<section class="pc-sec" data-slot="${m.slot}">${head}<div class="panel pc-away"><span class="chip bad">away</span> ${esc(c.why || m.name + ' is not reachable from this Mac. Its cards show here as away, with no controls.')}</div></section>`;
    if (c.error) return `<section class="pc-sec" data-slot="${m.slot}">${head}<div class="note bad">${esc(c.error)}</div></section>`;
    const pend = (c.pending || []).map((p) => `<div class="pc-job" data-card="${esc(p.key)}"><div class="pc-h"><b class="pc-n">${esc(p.name)}</b><span class="chip warn">waiting</span></div><div class="muted small">${esc(p.camera ? p.camera + '. ' : '')}Nothing is copied until you start it.</div><div class="pc-acts">${btn('start', m.slot, p.key, ca.ok, ca.why)}</div></div>`);
    const jobs = (c.jobs || []).filter((j) => !['done'].includes(j.state)).slice(0, 12).map((j) => jobRow(m.slot, j, ca));
    const drv = (c.drives || []).map((d) => driveRow(m.slot, d, ca));
    const empty = !pend.length && !jobs.length && !drv.length;
    return `<section class="pc-sec" data-slot="${m.slot}">${head}${pend.join('')}${jobs.join('')}${drv.length ? `<h3 class="pc-sub">Drives and cards</h3>${drv.join('')}` : ''}${empty ? '<div class="muted pc-empty">Nothing to control on this Mac right now.</div>' : ''}</section>`;
  }
  function paint() {
    if (!host) return;
    const ca = canAct();
    const note = ca.ok ? '' : `<div class="note pc-off" role="status">Controls are off: ${esc(ca.why)}</div>`;
    host.innerHTML = note + (S.err && !S.macs.length ? `<div class="note bad">${esc(S.err)}</div>` : S.macs.map(section).join(''));
  }

  function sheet(verb, slot, subject, ctx) {
    const v = VERBS[verb], ca = canAct();
    if (!ca.ok || busy) return;
    const d = KIT.drawer({ title: v.title(subject), sub: slot !== undefined && S.macs.length > 1 ? esc((S.macs.find((m) => String(m.slot) === String(slot)) || {}).name || '') : '', html: `<p class="pc-body">${esc(v.body(subject, ctx || {}))}</p><div class="note pc-msg" hidden></div>`,
      foot: `<button type="button" class="btn" data-pc-cancel>Cancel</button> <button type="button" class="btn pri" data-pc-go>${esc(v.go)}</button>` });
    const msg = d.el.querySelector('.pc-msg'), go = d.el.querySelector('[data-pc-go]'), cancel = d.el.querySelector('[data-pc-cancel]');
    cancel.focus();                                                                                   /* Cancel is focused: Enter or Space does nothing */
    cancel.addEventListener('click', () => d.close());
    const id = rid();                                                                                 /* one id per sheet: a double tap, or a retry after a lost answer, acts once */
    let sent = false;
    go.addEventListener('click', async () => {
      if (sent && !go.dataset.retry) return;
      sent = true; busy = true; go.disabled = true; go.textContent = 'Waiting for the Mac...';
      const args = verb === 'start' ? { key: subject.key } : verb === 'eject' ? { mount: subject.mount } : { job: subject.id };
      try {
        const r = await cfg.act(slot, verb, args, id);
        busy = false;
        const text = verb === 'eject' ? `${subject.name}: Safe to unplug.` : v.done;
        d.close(true);
        if (cfg.say) cfg.say(text, 'ok');
        if (verb === 'dismiss' && cfg.undo) cfg.undo(`'${subject.card}' removed from the list.`, async () => { await cfg.act(slot, 'undismiss', { job: subject.id }, rid()); refresh(); });
      } catch (e) {
        busy = false; msg.hidden = false; msg.className = 'note bad pc-msg'; msg.textContent = e.message || 'The Mac did not accept this.';
        go.disabled = false; go.textContent = v.go; go.dataset.retry = '1'; sent = false;
      }
      refresh();
    });
  }

  function onClick(e) {
    const b = e.target.closest && e.target.closest('[data-pc]');
    if (!b || b.disabled) return;
    const verb = b.dataset.pc, slot = +b.dataset.slot, c = S.by[slot] || {};
    let subject, ctx;
    if (verb === 'start') subject = (c.pending || []).find((p) => p.key === b.dataset.id);
    else if (verb === 'eject') subject = (c.drives || []).find((d) => d.mount === b.dataset.id);
    else { subject = (c.jobs || []).find((j) => String(j.id) === b.dataset.id); ctx = subject && subject.can && subject.can[verb === 'start-over' ? 'start_over' : verb]; }
    if (subject) sheet(verb, slot, subject, ctx);
  }

  function mount(h, c) {
    host = h; cfg = c; host.addEventListener('click', onClick);
    clearInterval(timer); timer = setInterval(() => { if (!document.hidden && host.isConnected && !busy) refresh(); }, 5000);
    paint(); return refresh();
  }
  const api = { mount, refresh, repaint: paint, state: () => S, sheet };
  window.__pctl = api;
  return api;
})();
