'use strict';
/* CONTROLS FOR BOTH MACS: Start offload, Stop, Restart, Cancel, Retry, Remove from list, Start over and Eject, for THIS Mac and for the other Mac of the group, one panel.
   Used by the phone page (/m), by the desktop page (Setup, Phone) and by the Offload page (the other Mac). The server is the rule: every button shows the reason the Mac gave BEFORE the tap
   ("Safe" / "Not safe yet: why", in words on screen, not only in a tooltip), every action opens a confirm sheet with the SAFE button focused (a tap outside, Esc or that button does nothing),
   carries a request id (a double tap acts once; a retry after a lost answer keeps the id) and the answer is waited for, never assumed (15 s, then "No answer from the Mac").
   A Mac that is away shows "away" with NO controls. Never anything that formats, erases or deletes media: this file has no such button.
   Uses esc, KIT (kit.js). The page gives it a transport:  PCtl.mount(host, { get(path) -> json, act(slot, verb, args, rid) -> json (a failed answer throws Error(text)), can() -> {ok, why}, say(text), undo(text, fn), others }).
   Test hooks: window.__pctl.refresh(), .state(). */
const PCtl = (() => {
  /* cls: pri = a normal step, warn = hard to take back (Eject), danger = stops or hides work (Stop, Cancel job, Remove from list, Start over) */
  const VERBS = {
    start: { label: 'Start offload', cls: 'pri', title: (j) => `Start offload for ${j.name}`, body: () => 'The card is copied to the backup drives chosen for this project. Nothing on the card is changed.', go: 'Start offload', done: 'Offload started.', back: 'Cancel' },
    stop: { label: 'Stop', cls: 'danger', title: (j) => `Stop ${j.card}`, body: () => 'The copy halts at the end of the file it is on. Files already copied stay. You can restart it.', go: 'Stop', done: 'Stopping at the end of this file.', back: 'Cancel' },
    restart: { label: 'Restart', cls: 'pri', title: (j) => `Restart ${j.card}`, body: () => 'Only the files that are not finished are copied again. Verified files are not copied twice.', go: 'Restart', done: 'Restarted.', back: 'Cancel' },
    cancel: { label: 'Cancel job', cls: 'danger', title: (j) => `Cancel the job ${j.card}`, body: () => 'It has copied nothing. Only the job is canceled; no file on any drive is touched.', go: 'Cancel job', done: 'Canceled.', back: 'Back' },
    retry: { label: 'Retry', cls: 'pri', title: (j) => `Retry ${j.card}`, body: () => 'Failed files and a failed MHL are redone. Nothing is written to the card.', go: 'Retry', done: 'Retrying.', back: 'Cancel' },
    dismiss: { label: 'Remove from list', cls: 'danger', title: (j) => `Remove '${j.card}' from the list`, body: (j, c) => `It stopped ${c.age_s != null ? ago(c.age_s) : 'a while'} ago. Files on the drives are not touched. You can bring it back for 5 minutes right after, later on the Mac.`, go: 'Remove from list', done: 'Removed from the list.', back: 'Keep it' },
    'start-over': { label: 'Start over', cls: 'danger', title: (j) => `Start ${j.card} over`, body: () => 'The first attempt stays as it is, marked abandoned, with its files. The card is copied again into a new folder.', go: 'Start over', done: 'Started over.', back: 'Cancel' },
    eject: { label: 'Eject', cls: 'warn', title: (d) => `Eject '${d.name}'`, body: (d) => `${(d.notes || []).join(' ')} It will power down so you can unplug it.`, go: 'Eject', done: 'Safe to unplug.', back: 'Cancel' },
  };
  const ago = (s) => (s < 5400 ? Math.max(1, Math.round(s / 60)) + ' min' : (s / 3600).toFixed(1) + ' hours');
  const rid = () => (window.crypto && crypto.randomUUID ? crypto.randomUUID().replace(/-/g, '') : Array.from({ length: 32 }, () => Math.floor(Math.random() * 16).toString(16)).join(''));
  const TIMEOUT_MS = 15000, NOANSWER = 'No answer from the Mac. It may still have done it: check the list before you try again.';
  /* THE MAC PICKER (his choice: "Picker with All Macs"): a native <select> (44 px, never a hover menu) above the sections. All Macs (default) · each Mac by name; an away Mac stays selectable and says "away".
     The choice is a UI preference only, kept in this browser. Picking one Mac shows only that Mac's cards and buttons. */
  const PICK_KEY = 'dit-pc-pick';
  const getPick = () => { try { return localStorage.getItem(PICK_KEY) || 'all'; } catch (e) { return 'all'; } };
  const setPick = (v) => { try { localStorage.setItem(PICK_KEY, v); } catch (e) {} };
  const pickNow = () => { const p = getPick(); return p === 'all' || S.macs.some((m) => String(m.slot) === p) ? p : 'all'; };
  let cfg = null, host = null, S = { macs: [], by: {}, err: '', at: 0 }, busy = false, timer = 0, sig = '', noted = {};

  async function refresh() {
    if (!cfg) return;
    try {
      const m = await cfg.get('/phone/macs');
      const by = {};
      await Promise.all((m.macs || []).filter((x) => (!cfg.others || !x.this) && (x.this || x.controllable !== false)).map(async (x) => { try { by[x.slot] = await cfg.get('/phone/controls?mac=' + x.slot); } catch (e) { by[x.slot] = { error: e.message, jobs: [], drives: [], pending: [] }; } }));
      S = { macs: m.macs || [], by, err: '', at: Date.now() };
    } catch (e) { S.err = e.message || 'Cannot read the controls'; }
    paint();
  }
  const canAct = () => (cfg && cfg.can ? cfg.can() : { ok: true, why: '' });
  const macName = (slot) => (S.macs.find((m) => String(m.slot) === String(slot)) || {}).name || '';
  const multi = () => S.macs.length > 1;

  /* a button that cannot be used is aria-disabled (it stays in the tab order and can be read), carries its reason on screen and in aria-describedby */
  function btn(verb, slot, id, subject, enabled, whyId) {
    const v = VERBS[verb], on = enabled ? '' : ' aria-disabled="true"';
    const who = esc(subject + (multi() && macName(slot) ? ' on ' + macName(slot) : ''));
    return `<button type="button" class="btn pc-btn pc-${v.cls}${enabled ? '' : ' is-off'}" data-pc="${verb}" data-slot="${slot}" data-id="${esc(id)}"${on} aria-label="${esc(v.label)} ${who}"${enabled ? '' : ` aria-describedby="${whyId}"`}>${esc(v.label)}</button>`;
  }
  function jobRow(slot, j, ca) {
    const c = j.can || {}, rows = [], k = `${slot}-j${j.id}`, off = !ca.ok;
    const show = (verb, key) => { const r = c[key || verb]; if (r && r.ok) rows.push(btn(verb, slot, j.id, j.card, !off, 'pcn')); };
    show('stop'); show('restart'); show('cancel'); show('retry'); show('start-over', 'start_over'); show('dismiss');
    let why = '';
    if (!rows.length) {
      const d = c.dismiss; if (d && !d.ok && ['failed', 'cancelled', 'paused', 'queued', 'waiting', 'blocked'].includes(j.state)) why = 'Not yet: ' + d.why;
      else if (c.cancel && !c.cancel.ok && j.state === 'paused') why = c.cancel.why;
    }
    const note = noted[k] ? `<span class="chip warn">${esc(noted[k].text)}</span>` : '';
    return `<div class="pc-job" role="listitem" data-job="${esc(j.id)}"><div class="pc-h"><b class="pc-n">${esc(j.card)}</b>${note}<span class="chip ${j.state === 'running' ? 'ok' : ['failed', 'attention', 'mhl_error', 'one_copy', 'blocked'].includes(j.state) ? 'bad' : 'warn'}">${esc(j.state.replace('_', ' '))}</span></div>${why ? `<div class="muted small pc-why">${esc(why)}</div>` : ''}${rows.length ? `<div class="pc-acts">${rows.join('')}</div>` : ''}</div>`;
  }
  function driveRow(slot, d, ca) {
    const safe = d.ok, id = `pcd${slot}-${esc(d.name).replace(/[^A-Za-z0-9]/g, '')}`;
    return `<div class="pc-drive" role="listitem" data-mount="${esc(d.mount)}"><div class="pc-h"><b class="pc-n">${esc(d.name)}</b><span class="chip">${d.kind === 'card' ? 'card' : 'drive'}</span></div>
      <div class="pc-safe ${safe ? 'ok' : 'bad'}" id="${id}">${safe ? 'Safe to eject' : 'Not safe yet: ' + esc(d.why)}</div>
      <div class="pc-acts">${btn('eject', slot, d.mount, d.name, safe && ca.ok, safe ? 'pcn' : id)}</div></div>`;
  }
  function pickHtml() {
    if (!cfg.picker || cfg.hidePicker || S.macs.length < 2) return '';
    const p = pickNow();
    return `<div class="pc-pickrow"><label for="pc-pick">Show</label><select class="pc-pick" id="pc-pick" aria-label="Show which Mac"><option value="all"${p === 'all' ? ' selected' : ''}>All Macs</option>${S.macs.map((m) => `<option value="${m.slot}"${String(m.slot) === p ? ' selected' : ''}>${esc(m.name || 'Mac')}${m.this ? ' (this Mac)' : ''}${m.up === false ? ' (away)' : ''}</option>`).join('')}</select></div>`;
  }
  function sectionBody(m) {
    const c = S.by[m.slot] || {}, ca = canAct(), hid = 'pch' + m.slot;
    const head = `<h2 class="sec pc-mac" id="${hid}">${m.this ? 'This Mac' + (multi() && m.name ? ' · ' + esc(m.name) : '') : esc(m.name)}</h2>`;
    const sec = (inner) => `<section class="pc-sec" data-slot="${m.slot}" aria-labelledby="${hid}">${head}${inner}</section>`;
    if (!m.this && (c.away || m.up === false)) return sec(`<div class="panel pc-away"><span class="chip bad">away</span> ${esc(c.why || m.name + ' is not reachable from this Mac. Its cards show here as away, with no controls.')}</div>`);
    if (!m.this && m.controllable === false) return sec(`<div class="panel pc-away"><span class="chip warn">not ready</span> ${esc(m.name)} is paired but its address is not known yet. Its controls appear once the two Macs have synced.</div>`);       /* F37: never "Nothing to control" for a Mac we simply cannot ask yet */
    if (c.error) return sec(`<div class="note bad">${esc(c.error)}</div>`);
    const pend = (c.pending || []).map((p) => `<div class="pc-job" role="listitem" data-card="${esc(p.key)}"><div class="pc-h"><b class="pc-n">${esc(p.name)}</b><span class="chip warn">waiting</span></div><div class="muted small">${esc(p.camera ? p.camera + '. ' : '')}Nothing is copied until you start it.</div><div class="pc-acts">${btn('start', m.slot, p.key, p.name, ca.ok, 'pcn')}</div></div>`);
    const jobs = (c.jobs || []).filter((j) => !['done'].includes(j.state)).slice(0, 12).map((j) => jobRow(m.slot, j, ca));
    const drv = (c.drives || []).map((d) => driveRow(m.slot, d, ca));
    const empty = !pend.length && !jobs.length && !drv.length;
    return sec(`<div role="list" aria-label="Offloads on ${esc(m.name || 'this Mac')}">${pend.join('')}${jobs.join('')}</div>${drv.length ? `<h3 class="pc-sub">Drives and cards</h3><div role="list" aria-label="Drives and cards on ${esc(m.name || 'this Mac')}">${drv.join('')}</div>` : ''}${empty ? '<div class="muted pc-empty">Nothing to control on this Mac right now.</div>' : ''}`);
  }
  /* another Mac on a phone-width page is a collapsible section under This Mac: it never pushes This Mac's cards down. The choice is remembered per Mac. */
  function section(m) {
    const body = sectionBody(m);
    if (m.this || cfg.others || pickNow() !== 'all') return body;                           /* one Mac picked: no fold, just that Mac */
    const k = 'dit-pc-open-' + m.slot; let open = innerWidth > 760; try { const v = localStorage.getItem(k); if (v !== null) open = v === '1'; } catch (e) {}
    return `<details class="pc-fold" data-fold="${m.slot}"${open ? ' open' : ''}><summary class="pc-sum"><b>${esc(m.name)}</b><span class="muted small"> ${m.up === false ? 'away' : 'cards, jobs and drives'}</span></summary>${body}</details>`;
  }
  /* repaint only when something changed, and keep the focus where it was (a 5 s refresh must never steal it or swallow a tap) */
  function paint() {
    if (!host) return;
    const ca = canAct();
    const note = ca.ok ? '' : `<div class="note pc-off" id="pcn" role="note">Controls are off: ${esc(ca.why)}</div>`;
    const html = pickHtml() + note + (S.err && !S.macs.length ? `<div class="note bad" role="alert">${esc(S.err)}</div>` : S.macs.filter((m) => (!cfg.others || !m.this) && (!cfg.picker || pickNow() === 'all' || String(m.slot) === pickNow())).map(section).join(''));
    if (html === sig) return;
    const a = document.activeElement, keep = a && host.contains(a) && a.dataset && a.dataset.pc ? { pc: a.dataset.pc, slot: a.dataset.slot, id: a.dataset.id } : null;
    const open = new Set([...host.querySelectorAll('details[open]')].map((d) => d.dataset.fold));
    sig = html; host.innerHTML = html;
    document.dispatchEvent(new CustomEvent('pc-paint', { detail: { pick: pickNow(), macs: S.macs } }));
    if (keep) { const n = [...host.querySelectorAll('[data-pc]')].find((b) => b.dataset.pc === keep.pc && b.dataset.slot === keep.slot && b.dataset.id === keep.id); if (n) n.focus(); }
  }
  const withTimeout = (p) => new Promise((ok, no) => { const t = setTimeout(() => no(new Error(NOANSWER)), TIMEOUT_MS); p.then((v) => { clearTimeout(t); ok(v); }, (e) => { clearTimeout(t); no(e); }); });

  function sheet(verb, slot, subject, ctx) {
    const v = VERBS[verb], ca = canAct();
    if (!ca.ok || busy) return;
    const opener = document.activeElement, mac = multi() ? macName(slot) : '';
    const root = document.querySelector('.app');
    const done = () => { busy = false; if (root) root.removeAttribute('inert'); };
    const d = KIT.drawer({ title: v.title(subject) + (mac ? ' on ' + mac : '') + '?', html: `<p class="pc-body">${esc(v.body(subject, ctx || {}))}</p><div class="note pc-msg" role="alert" hidden></div>`,
      foot: `<button type="button" class="btn" data-pc-cancel>${esc(v.back)}</button> <button type="button" class="btn pc-${v.cls}" data-pc-go>${esc(v.go)}</button>`, onclose: done });
    if (root) root.setAttribute('inert', '');                                                          /* the page behind the sheet cannot be reached by Tab or a screen reader */
    const msg = d.el.querySelector('.pc-msg'), go = d.el.querySelector('[data-pc-go]'), cancel = d.el.querySelector('[data-pc-cancel]');
    cancel.focus();                                                                                   /* the SAFE button is focused: Enter or Space does nothing */
    cancel.addEventListener('click', () => d.close());
    const id = rid();                                                                                 /* one id per sheet: a double tap, or a retry after a lost answer, acts once */
    let sent = false;
    go.addEventListener('click', async () => {
      if (sent && !go.dataset.retry) return;
      sent = true; busy = true; go.setAttribute('aria-disabled', 'true'); go.textContent = 'Waiting for the Mac...'; msg.hidden = true;
      const args = verb === 'start' ? { key: subject.key } : verb === 'eject' ? { mount: subject.mount } : { job: subject.id };
      try {
        await withTimeout(cfg.act(slot, verb, args, id));
        done();
        const text = verb === 'eject' ? `${subject.name}: Safe to unplug.` : v.done;
        d.close(true);
        if (opener && opener.isConnected && opener.focus) opener.focus(); else { const h = host && host.querySelector('.pc-mac'); if (h) { h.tabIndex = -1; h.focus(); } }
        if (verb === 'stop' || verb === 'restart') { noted[`${slot}-j${subject.id}`] = { text: verb === 'stop' ? 'stopping...' : 'restarting...', at: Date.now() }; setTimeout(() => { delete noted[`${slot}-j${subject.id}`]; sig = ''; paint(); }, 20000); }
        if (cfg.say) cfg.say(text, 'ok');
        if (verb === 'dismiss' && cfg.undo) cfg.undo(`'${subject.card}' removed from the list.`, async () => { await cfg.act(slot, 'undismiss', { job: subject.id }, rid()); refresh(); });
      } catch (e) {
        busy = false; msg.hidden = false; msg.textContent = e.message || 'The Mac did not accept this.';
        go.removeAttribute('aria-disabled'); go.textContent = v.go; go.dataset.retry = '1'; sent = false; go.focus();
      }
      sig = ''; refresh();
    });
  }

  function onClick(e) {
    const b = e.target.closest && e.target.closest('[data-pc]');
    if (!b) return;
    if (b.getAttribute('aria-disabled') === 'true') { const n = document.getElementById(b.getAttribute('aria-describedby') || ''); if (n && cfg.say) cfg.say(n.textContent.trim()); return; }       /* a refused tap says why instead of doing nothing */
    const verb = b.dataset.pc, slot = +b.dataset.slot, c = S.by[slot] || {};
    let subject, ctx;
    if (verb === 'start') subject = (c.pending || []).find((p) => p.key === b.dataset.id);
    else if (verb === 'eject') subject = (c.drives || []).find((d) => d.mount === b.dataset.id);
    else { subject = (c.jobs || []).find((j) => String(j.id) === b.dataset.id); ctx = subject && subject.can && subject.can[verb === 'start-over' ? 'start_over' : verb]; }
    if (subject) sheet(verb, slot, subject, ctx);
  }

  function mount(h, c) {
    host = h; cfg = c; sig = ''; host.addEventListener('click', onClick);
    host.addEventListener('change', (e) => { if (e.target.classList && e.target.classList.contains('pc-pick')) { setPick(e.target.value); sig = ''; paint(); const s = host.querySelector('.pc-pick'); if (s) s.focus(); } });
    host.addEventListener('toggle', (e) => { const f = e.target.closest && e.target.closest('[data-fold]'); if (f) { try { localStorage.setItem('dit-pc-open-' + f.dataset.fold, f.open ? '1' : '0'); } catch (x) {} } }, true);
    clearInterval(timer); timer = setInterval(() => { if (!document.hidden && host.isConnected && !busy) refresh(); }, 5000);
    paint(); return refresh();
  }
  const api = { getPick, setPick, pickNow, mount, refresh, repaint: () => { sig = ''; paint(); }, state: () => S, sheet };
  window.__pctl = api;
  return api;
})();
