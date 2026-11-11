'use strict';
/* Card safety screens (spec: the maintainer's design notes section 7), built on the real routes of this branch:
   GET /api/clearance/<job>, POST /api/clearance/(sign|withdraw|<job>/recheck-card), GET /api/job/<id>/decode, POST /api/job/<id>/decode/recheck, GET /api/gaps,
   POST /api/gaps/(explain|reopen), GET /api/day/<id>/closing, POST /api/expect (merge).
   What is here: the clearance row and the two chips on the card tile (patched in place), the clearance drawer (every state), the decode list, gaps (drawer + Reports panel),
   "mark gap as explained", the cards-expected editor in Setup, the day-close list and the "N of M cleared" chip.
   NO JUMPS: every control keeps its box in every state; changing text sits in a reserved slot; selected and unselected differ only in color.
   Classic script, loaded after app.js / kit.js / editors.js. Uses $, $$, esc, api, S, KIT, toast, poll, show, fb, madeAt. No native dialog, ever. */
(() => {
  const T = window.SAFE_T || {};
  const LV = (l) => (l === 'ok' || l === 'warn' || l === 'bad' ? l : l === 'muted' || l === 'neutral' ? 'muted' : '');
  const CK = '<svg class="sf-ck" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  const agent = (via) => (/^door:/.test(via || '') ? ' · entered by the ' + String(via).slice(5) + ' agent' : '');   /* plain text: wrap it in esc() before it goes into HTML (an agent name is typed by whoever calls the door) */
  async function post(path, body) {
    const r = await fetch('/api' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    let j = {}; try { j = await r.json(); } catch (e) {}
    return { ok: r.ok, status: r.status, j };
  }
  const jobOf = (id) => { const st = S.st || {}; return [].concat(st.cards || [], st.recent_jobs || []).find((c) => c.job_id == id) || null; };

  /* ================= the card tile ================= */
  const decodeLv = (t) => /failed/i.test(t) ? 'bad' : /all OK/i.test(t) ? 'ok' : /checking|waiting|not checked/i.test(t) ? 'warn' : '';
  const gapLv = (t) => /none/i.test(t) ? 'ok' : /checking|after/i.test(t) ? '' : 'warn';
  function chipsHtml(c) {
    const dt = c.decode_chip || 'Decode: after the copy', gt = c.gap_chip || 'Gaps: after the copy';
    return `<div class="sf-chips" data-sf-chips><button type="button" class="chip sf-chip" data-sf-dc data-a="clearance" data-id="${c.job_id}" data-sec="decode" data-lv="${decodeLv(dt)}" title="${esc(dt)}">${esc(dt)}</button><button type="button" class="chip sf-chip" data-sf-gc data-a="clearance" data-id="${c.job_id}" data-sec="gaps" data-lv="${gapLv(gt)}" title="${esc(gt)}">${esc(gt)}</button></div>`;
  }
  function tile(c) {
    const cl = c.clearance; if (!c.job_id || !cl) return '';
    const ok = cl.state === 'cleared';
    const who = [c.card_label, c.camera].filter(Boolean).join(', ');
    return `<div class="sf-row" data-sf-row data-lv="${LV(cl.level)}"><span class="sf-t" data-sf-t title="${esc(cl.text)}">${ok ? CK : ''}${esc(cl.text)}</span><button type="button" class="btn sf-b" data-a="clearance" data-id="${c.job_id}" ${cl.state === 'not_ready' ? 'disabled' : ''} aria-label="Clearance${who ? ' for card ' + esc(who) : ''}" title="${esc(T.help)}">Clearance</button></div>${chipsHtml(c)}`;
  }
  /* the tile is patched in place: the row text, the chips and the button state change, nothing is replaced, so focus and hover stay */
  function patchTile(n, c) {
    const cl = c.clearance, row = n.querySelector('[data-sf-row]'); if (!cl || !row) return;
    const t = row.querySelector('[data-sf-t]'), ok = cl.state === 'cleared', txt = (ok ? '✓ ' : '') + cl.text;
    if (t.dataset.k !== txt) { t.dataset.k = txt; t.title = cl.text; t.innerHTML = (ok ? CK : '') + esc(cl.text); }
    if (row.dataset.lv !== LV(cl.level)) row.dataset.lv = LV(cl.level);
    const b = row.querySelector('button'); const dis = cl.state === 'not_ready'; if (b.disabled !== dis) b.disabled = dis;
    const dt = c.decode_chip || 'Decode: after the copy', gt = c.gap_chip || 'Gaps: after the copy';
    const d1 = n.querySelector('[data-sf-dc]'), g1 = n.querySelector('[data-sf-gc]');
    if (d1 && d1.textContent !== dt) { d1.textContent = dt; d1.title = dt; d1.dataset.lv = decodeLv(dt); }
    if (g1 && g1.textContent !== gt) { g1.textContent = gt; g1.title = gt; g1.dataset.lv = gapLv(gt); }
  }
  function replug(c) {
    const r = c.replug; if (!r || !r.text) return '';
    if (r.level === 'neutral' && c.clearance && c.clearance.state === 'none') return '';      /* the tile row already says "Not cleared to format in the camera" with its Clearance button: one line, not two */
    return `<div class="note ${r.level === 'bad' ? 'bad' : r.level === 'ok' ? 'ok' : ''}" data-sf-replug role="status">${esc(r.text)} <button type="button" class="btn ghost sf-link" data-a="clearance" data-id="${c.job_id}">Open clearance</button></div>`;
  }
  function dayChip() {
    const el = $('#sf-day'); if (!el || !S.st) return;
    const day = S.st.day, jobs = new Map();
    [].concat(S.st.cards || [], S.st.recent_jobs || []).forEach((c) => { if (c.job_id && c.state === 'done' && (!day || c.day_id === day.id)) jobs.set(c.job_id, c); });
    const done = [...jobs.values()], cleared = done.filter((c) => c.clearance && c.clearance.state === 'cleared').length;
    const txt = `${cleared} of ${done.length} cards cleared to format in the camera`;
    if (el.textContent !== txt) { el.textContent = txt; el.dataset.lv = done.length && cleared === done.length ? 'ok' : ''; }
  }

  /* ================= the clearance drawer ================= */
  let P = null;
  const OPEN_STATES = ['cleared', 'invalid', 'disputed'];
  const sTxt = (x) => (x == null ? '' : String(x));
  function topHtml(d) {
    return `<div class="sf-top"><span class="chip sf-state" data-lv="${d.status === 'cleared' ? 'ok' : ['invalid', 'disputed', 'blocked'].includes(d.status) ? 'bad' : d.status === 'withdrawn' ? 'warn' : ''}">${esc(T.states[d.status] || d.status)}</span>${window.delChip ? window.delChip(d) : ''}<p class="sf-lead">${esc(d.note || T.lead)}</p></div>${d.status_reason ? `<p class="sf-st" data-lv="bad" style="min-height:0">${esc(d.status_reason)}</p>` : ''}`;
  }
  function blockersHtml(d) {
    const b = d.blockers || []; if (!b.length) return '';
    return `<h3>Why it cannot be cleared yet</h3>${b.map((x, i) => `<div class="sf-blk ${x.skippable ? '' : 'hard'}"><span>${esc(x.text)}</span>${x.skippable ? `<button type="button" class="btn sf-tog" data-fk="skip:${i}" data-skip="${esc(x.id)}" aria-pressed="${P.skip.has(x.id)}" aria-label="Sign without this check: ${esc(String(x.text).slice(0, 90))}">${P.skip.has(x.id) ? 'Will sign without this check' : 'Sign without this check'}</button>` : '<span></span>'}</div>`).join('')}`;
  }
  function copiesHtml(d) {
    const cs = d.copies || [];
    return `<h3>Copies <span class="chip">${cs.filter((x) => x.state === 'complete').length} of ${cs.length}</span></h3>${cs.map((x) => `<div class="sf-r"><b>Copy ${esc(x.role)}</b> · ${esc(x.drive || 'no drive')} · ${esc(x.files)} files · ${x.mhl_ok ? 'MHL checked' : 'MHL ' + esc(x.mhl || 'missing')} · ${x.connected ? 'connected' : 'not connected'}${x.verified_at ? ' · recorded as verified ' + esc(madeAt(x.verified_at)) : ''}<span class="muted">${esc(x.how || '')}</span></div>`).join('')}
      <div class="sf-acts"><button type="button" class="btn" data-fk="reverify" data-act="reverify" ${S.ro ? 'disabled' : ''}>Check the copies again</button></div><p class="sf-st" data-st="copies" role="status" aria-live="polite">${esc(P.msg.copies || '')}</p>`;
  }
  function cardHtml(d) {
    const r = d.card_recheck || {};
    return `<h3>The card now <span class="chip">${esc(r.state || 'not_run').replace(/_/g, ' ')}</span></h3><div class="sf-r">${esc(r.text || '')}${r.here ? '' : '<span class="muted">Not plugged into this Mac. If it is in the other Mac\'s reader, sign on that Mac.</span>'}</div>
      <div class="sf-acts"><button type="button" class="btn" data-fk="recheck" data-act="recheck" ${S.ro || !r.here || r.state === 'checking' ? 'disabled' : ''}>Check the card now</button></div>`;
  }
  function decodeHtml(d) {
    const x = d.decode || {}, c = x.counts || {}, worst = (x.worst || []).slice(0, 8);
    return `<h3>Decode check <span class="chip">${esc((x.chip || '').replace('Decode: ', '') || 'not checked')}</span></h3><div class="sf-r">${esc(x.summary || 'Decode check: not available')}</div>
      ${worst.map((w) => `<div class="sf-r"><b class="mono">${esc(String(w.rel).split('/').pop())}</b> · ${esc(w.state)}<span class="muted">${esc(w.text || '')}</span></div>`).join('')}
      <div class="sf-acts"><button type="button" class="btn" data-fk="dlist" data-act="dlist">Show all ${c.total != null ? c.total : ''}</button><button type="button" class="btn" data-fk="drecheck" data-act="drecheck" ${S.ro ? 'disabled' : ''}>Check again</button><button type="button" class="btn" data-fk="dnow" data-act="dnow" ${S.ro || !c.pending ? 'disabled' : ''}>Check now</button></div>
      <p class="sf-st" data-st="decode" role="status" aria-live="polite">${esc(P.msg.decode || '')}</p><p class="sf-lead">${esc(x.help || '')}</p>`;
  }
  const SEQ_PICKS = ['Camera counter reset', 'Card renamed', 'Card not offloaded yet'];
  /* the Dismiss button and its hint follow the reason field as he types (drawer); the reason is read from the field state in the click, before any await */
  function syncSeq() { const s = P && P.body.querySelector('[data-act="exsave"]'), h = P && P.body.querySelector('[data-exhint]'); if (!s || !h) return; const ok = P.exNote.trim().length >= 3; s.disabled = !ok; h.hidden = ok; }
  function gapsHtml(d) {
    const g = d.gaps || {}, open = g.open || [], ex = (g.explained || []).concat(P.exp || []), info = g.day_info || [];
    const row = (o) => `<div class="sf-gap"><span>${esc(o.text)}</span><button type="button" class="btn" data-fk="ex:${esc(o.id)}" data-act="explain" data-gid="${esc(o.id)}" aria-pressed="${P.sel === o.id}" aria-label="Explain gap: ${esc(String(o.text).slice(0, 90))}">Explain</button></div>`;
    const sel = open.find((o) => o.id === P.sel), rsel = ex.find((o) => 'r' + o.id === P.sel);
    const tl = !!(sel && sel.kind === 'title'), noWhy = tl && P.exNote.trim().length < 3;      /* a card-sequence warning goes away only with a typed reason */
    const quick = tl ? `<div class="row sf-qp" role="group" aria-label="Quick reasons">${SEQ_PICKS.map((q) => `<button type="button" class="btn" data-fk="qp:${esc(q)}" data-act="qpick" data-q="${esc(q)}">${esc(q)}</button>`).join('')}</div>` : '';
    const editor = sel || rsel ? `<div class="sf-edit" data-edit><b>${rsel ? 'Reopen: ' : 'Explaining: '}</b><span class="small">${esc((sel || rsel).text)}</span><div class="row"><label class="f">Your name<input data-exw value="${esc(P.exWho)}" maxlength="60"></label><label class="f">${rsel ? 'Why reopen' : tl ? 'Why did the sequence break?' : 'What happened'}<input data-exn value="${esc(P.exNote)}" maxlength="500"></label></div>${quick}<div class="row"><button type="button" class="btn pri" data-fk="exsave" data-act="exsave" ${noWhy ? 'disabled' : ''}>${rsel ? 'Reopen the gap' : tl ? 'Dismiss with this reason' : 'Save explanation'}</button><button type="button" class="btn" data-fk="excancel" data-act="excancel">Cancel</button>${tl ? `<span class="muted small" data-exhint ${noWhy ? '' : 'hidden'}>Type why the sequence broke to dismiss</span>` : ''}</div></div>`
      : `<div class="sf-edit" data-edit><span class="muted">${esc(T.noGap)}</span></div>`;
    return `<h3>Missing clips and cards <span class="chip">${open.length} open</span></h3><div class="sf-r">${esc(g.summary || 'No gap information')}</div>${open.map(row).join('')}
      ${info.length ? `<div class="sf-r"><b>Elsewhere (information, no tick)</b>${info.map((i) => `<span class="muted">${esc(i.text)}</span>`).join('')}</div>` : ''}
      ${ex.length ? `<div class="sf-r"><b>Explained</b></div>${ex.map((e) => `<div class="sf-gap"><span>${esc(e.text)}<span class="muted">${esc(e.who || '')}${e.note ? ': ' + esc(e.note) : ''}</span></span><button type="button" class="btn" data-fk="re:${esc(e.id)}" data-act="reopen" data-gid="${esc(e.id)}" aria-pressed="${P.sel === 'r' + e.id}" aria-label="Reopen gap: ${esc(String(e.text).slice(0, 90))}">Reopen</button></div>`).join('')}` : ''}${editor}
      <p class="sf-st" data-st="gaps" role="status" aria-live="polite">${esc(P.msg.gaps || '')}</p>`;
  }
  function syncHtml(d) {
    const s = d.sync;
    if (!s || s.available === false) return `<h3>Sync sound <span class="chip">information only</span></h3><div class="sf-r">${esc(T.noSync)}</div>`;
    const v = s.video || {}, a = s.sound || {}, ex = (o) => Object.values(o || {}).reduce((p, q) => p + (+q || 0), 0);
    const items = (s.items || []).slice(0, 20);
    return `<h3>Sync sound <span class="chip">information only, never blocks</span></h3><div class="sf-r">${esc(s.summary || '')}</div>
      <div class="sf-r small">Pictures: ${v.clips || 0} clips, ${v.matched || 0} matched, ${v.candidates || 0} possible, ${v.not_placed || 0} not placed, ${v.waiting || 0} waiting, ${ex(v.explained)} need no sound.<span class="muted">Sound: ${a.files || 0} files, ${a.matched || 0} matched, ${a.unmatched || 0} unmatched, ${a.waiting || 0} waiting, ${ex(a.explained)} explained (wild, room tone, false start).</span></div>
      ${items.map((i, k) => `<div class="sf-gap"><span><b class="mono">${esc(i.name || String(i.rel).split('/').pop())}</b> · ${esc(i.state || '')}<span class="muted">${esc(i.reason || '')}</span></span><button type="button" class="btn" data-fk="sy:${k}" data-act="syshow" data-q="${esc(i.name || String(i.rel).split('/').pop())}" aria-label="Show clip ${esc(i.name || String(i.rel).split('/').pop())}">Show</button></div>`).join('')}
      <div class="sf-acts"><button type="button" class="btn" data-fk="sreport" data-act="sreport">Sound report</button></div>`;
  }
  function soundHtml(d) {
    const s = ((d.decode || {}).sound) || {}, n = (s.ok || 0) + (s.truncated || 0) + (s.unreadable || 0) + (s.warn || 0); if (!n) return '';
    const w = (d.warnings || []).find((x) => x.id === 'sound.bad');
    return `<h3>Sound files</h3><div class="sf-r">Sound files: ${s.ok || 0} OK${s.truncated ? ', ' + s.truncated + ' truncated' : ''}${s.unreadable ? ', ' + s.unreadable + ' unreadable' : ''}${s.warn ? ', ' + s.warn + ' with notes' : ''}.${w ? `<span class="muted">${esc(w.text)}</span>` : ''}</div>`;
  }
  function warnHtml(d) {
    const ws = d.warnings || []; if (!ws.length) return '';
    return `<h3>Warnings to confirm <span class="chip">${ws.filter((w) => w.level !== 'info').length}</span></h3>${ws.map((w, i) => `<div class="sf-w" data-lv="${LV(w.level)}">${w.level === 'info' ? '<span></span>' : `<input type="checkbox" data-seen="${esc(w.id)}" id="sf-w${i}" aria-labelledby="sf-wt${i}" ${P.seen.has(w.id) ? 'checked' : ''}>`}${w.level === 'info' ? '<div>' : `<label class="sf-wl" for="sf-w${i}">`}<b id="sf-wt${i}">${w.level === 'info' ? '' : 'I have seen: '}${esc(w.title)}</b><span class="txt">${esc(w.text)}</span>${w.level === 'info' ? '</div>' : '</label>'}<button type="button" class="btn" data-fk="wj:${i}" data-act="jump" data-to="${esc(w.section || w.group || '')}" aria-label="Show: ${esc(w.title)}">Show</button></div>`).join('')}`;
  }
  function histHtml(d) {
    const h = d.history || []; if (!h.length) return '';
    return `<h3>History</h3><ul class="sf-hist">${h.map((x) => `<li><b>${x.kind === 'sign' ? 'Signed' : 'Withdrawn'}</b> · ${esc((x.who || []).join(', '))} · ${esc(madeAt(x.ts))}${x.host ? ' · ' + esc(x.host) : ''}${esc(agent(x.via))}${x.note ? '<br><span class="muted">' + esc(x.note) + '</span>' : ''}</li>`).join('')}</ul>`;
  }
  /* the warnings sit right after "Why it cannot be cleared yet" at every width: they are what the person must act on, and the foot sentence asks for them */
  const SECS = [['top', topHtml, 0], ['blockers', blockersHtml, 1], ['warn', warnHtml, 1], ['copies', copiesHtml, 1], ['card', cardHtml, 1], ['decode', decodeHtml, 1], ['gaps', gapsHtml, 1], ['sync', syncHtml, 1], ['sound', soundHtml, 1], ['hist', histHtml, 1]];
  function setSec(name, html) {
    const el = P.body.querySelector(`[data-sec="${name}"]`); if (!el) return;
    el.hidden = !html;
    if (P.sigs[name] === html) return; P.sigs[name] = html;
    const ae = document.activeElement, k = ae && el.contains(ae) && ae.dataset ? ae.dataset.fk : null, sc = P.scroller.scrollTop;
    el.innerHTML = html;
    if (k) { const n = el.querySelector(`[data-fk="${CSS.escape(k)}"]`); if (n) n.focus({ preventScroll: true }); }
    P.scroller.scrollTop = sc;
  }
  function render() {
    if (!P) return;
    const d = P.d;
    SECS.forEach(([n, fn]) => setSec(n, fn(d)));
    const dl = P.foot.querySelector('#sf-dl'); const names = (d.signers && d.signers.suggest) || [];
    if (dl.dataset.k !== names.join('|')) { dl.dataset.k = names.join('|'); dl.innerHTML = names.map((n) => `<option value="${esc(n)}">`).join(''); }
    const n1 = P.foot.querySelector('[data-n1]'); if (!P.n1Touched && !n1.value) n1.value = (d.signers && d.signers.prefill && d.signers.prefill[0]) || '';
    footSync();
  }
  function footSync() {
    if (!P) return;
    const d = P.d, f = P.foot, q = (s) => f.querySelector(s);
    const n1 = q('[data-n1]'), n2 = q('[data-n2]'), note = q('[data-note]'), rs = q('[data-reason]'), go = q('[data-go]'), back = q('[data-back]'), fs = q('[data-fs]'), rl = q('[data-rl] span');
    const mode = OPEN_STATES.includes(d.status) ? 'withdraw' : 'sign'; P.mode = mode;
    const nm1 = n1.value.trim(), nm2 = n2.value.trim(), why = rs.value.trim();
    let msg = '', lv = '', ready = false;
    if (P.lastMode && P.lastMode !== mode) { rs.value = ''; if (mode === 'sign') { n2.value = ''; note.value = ''; n2.dataset.shown = ''; } }
    P.lastMode = mode;
    if (S.ro || P.denied) { msg = T.roSign; lv = 'bad'; n1.disabled = n2.disabled = note.disabled = rs.disabled = true; go.disabled = true; go.textContent = mode === 'withdraw' ? 'Withdraw clearance' : 'Sign off'; back.disabled = true; setFs(fs, msg, lv); return; }
    if (mode === 'sign') {
      n1.disabled = n2.disabled = note.disabled = false; rs.disabled = !P.skip.size; rl.textContent = 'Reason, only if you skip a check';
      const hard = (d.blockers || []).filter((b) => !b.skippable), soft = (d.blockers || []).filter((b) => b.skippable && !P.skip.has(b.id));
      const warns = (d.warnings || []).filter((w) => w.level !== 'info' && !P.seen.has(w.id)), parts = [];
      if (hard.length) { msg = 'Cannot clear yet. ' + hard[0].text; lv = 'bad'; }
      else {
        if (nm1.length < 2) parts.push('add your name');
        if (warns.length) parts.push('tick ' + warns.length + ' warning' + (warns.length === 1 ? '' : 's'));
        if (soft.length) parts.push('check the card or choose to sign without the check');
        if (P.skip.size && why.length < 3) parts.push('type a reason for signing without a check');
        if (parts.length) msg = T.signHint + parts.join(', ') + '.'; else { ready = true; msg = P.step ? 'Press the button again to record that this card is cleared to format in the camera. This app formats nothing.' : 'Ready. Press Sign off, then confirm.'; }
      }
      if (P.flash) { msg = P.flash.t; lv = P.flash.lv; }
      go.textContent = P.step ? T.signConfirm : 'Sign off'; go.disabled = !ready; back.disabled = !P.step; go.classList.add('pri');
    } else {
      const c = d.clearance || {};
      n1.disabled = false; n2.disabled = true; note.disabled = true; rs.disabled = !P.step; rl.textContent = 'Reason for withdrawing';
      if (!n2.dataset.shown || n2.dataset.shown !== String(c.id)) { n2.dataset.shown = String(c.id); n2.value = (c.who || [])[1] || ''; note.value = c.note || ''; }
      const who = (c.who || []).join(', ');
      msg = d.status === 'cleared' ? `Cleared to format in the camera by ${who} · ${madeAt(c.ts)}${c.host ? ' · ' + c.host : ''}${agent(c.via)}${(c.skipped || []).length ? ' · signed without: ' + c.skipped.join(', ') : ''}` : (d.status_reason || 'Not valid');
      lv = d.status === 'cleared' ? 'ok' : 'bad';
      if (P.step) { ready = nm1.length >= 2 && why.length >= 3; if (!ready) { msg = 'To withdraw: add your name and the reason.'; lv = ''; } }
      else ready = true;
      if (P.flash) { msg = P.flash.t; lv = P.flash.lv; }
      go.textContent = P.step ? 'Confirm: withdraw' : (d.status === 'cleared' ? 'Withdraw clearance' : 'Withdraw all and start again'); go.disabled = !ready; go.classList.remove('pri'); back.disabled = !P.step;
      back.textContent = 'Keep it';
    }
    if (mode === 'sign') back.textContent = 'Back';
    setFs(fs, msg, lv);
    go.setAttribute('aria-describedby', 'sf-fs');
  }
  /* the foot sentence is a live region: write it only when the words change, so typing a name does not read it out again on every key */
  function setFs(fs, msg, lv) { if (fs.textContent !== msg) fs.textContent = msg; if (fs.dataset.lv !== lv) fs.dataset.lv = lv; }
  function footHtml() {
    return `<div class="sf-foot"><p class="sf-fs" id="sf-fs" data-fs role="status" aria-live="polite"></p>
      <div class="sf-fg"><label class="f">Your name<input id="sf-n1" data-n1 list="sf-dl" autocomplete="off" maxlength="60"></label><label class="f">Second name (optional)<input id="sf-n2" data-n2 list="sf-dl" autocomplete="off" maxlength="60"></label></div>
      <div class="sf-fg"><label class="f">Note (optional)<input id="sf-note" data-note maxlength="500"></label><label class="f" data-rl><span>Reason</span><input id="sf-reason" data-reason maxlength="500" disabled></label></div><datalist id="sf-dl"></datalist>
      <div class="sf-fb"><button type="button" id="sf-back" class="btn sf-back" data-back disabled>Back</button><button type="button" id="sf-go" class="btn pri" data-go disabled>Sign off</button><button type="button" id="sf-x" class="btn" data-x>Close</button></div></div>`;
  }
  const flash = (t, lv, ms) => { if (!P) return; P.flash = { t, lv: lv || '' }; clearTimeout(P.ft); P.ft = setTimeout(() => { if (P) { P.flash = null; footSync(); } }, ms || 6000); footSync(); };
  async function refresh(force) {
    if (!P || P.busy || (document.hidden && !force)) return;
    let j; try { j = await api('/clearance/' + P.id); } catch (e) { return; }
    if (!P) return; const raw = JSON.stringify(j); if (raw === P.raw && !force) return; P.raw = raw; adopt(j);
    if (P.autoSign && !(j.card_recheck && j.card_recheck.state === 'checking')) { P.autoSign = false; doSign(); }
  }
  function adopt(j) {
    P.d = j; const ids = new Set((j.warnings || []).map((w) => w.id)); [...P.seen].forEach((i) => { if (!ids.has(i)) P.seen.delete(i); });
    const bl = new Set((j.blockers || []).filter((b) => b.skippable).map((b) => b.id)); [...P.skip].forEach((i) => { if (!bl.has(i)) P.skip.delete(i); });
    if (P.sel && !(((j.gaps || {}).open || []).some((o) => o.id === P.sel) || ((j.gaps || {}).explained || []).concat(P.exp || []).some((o) => 'r' + o.id === P.sel))) P.sel = null;
    render();
  }
  async function doSign() {
    const f = P.foot, q = (s) => f.querySelector(s), d = P.d; P.busy = true;
    const body = { job_id: P.id, signed_by: [q('[data-n1]').value.trim(), q('[data-n2]').value.trim()].filter(Boolean), note: q('[data-note]').value.trim(), seen: [...P.seen], basis_hash: d.basis_hash, skipped: [...P.skip], skip_reason: P.skip.size ? q('[data-reason]').value.trim() : '' };
    const r = await post('/clearance/sign', body); if (!P) { poll(); return; } P.busy = false; P.step = 0;
    if (r.ok) { flash('Cleared to format in the camera. The card is recorded as checked and signed.', 'ok'); await refresh(true); poll(); return; }
    if (r.status === 403) { P.denied = true; footSync(); return; }
    if (r.status === 409 && r.j.panel) { adopt(r.j.panel); flash(T.stale, 'bad', 9000); return; }
    if (r.status === 409 && r.j.state === 'checking') { P.autoSign = true; flash('Checking the card against the copies. Signing continues when it is done.', ''); return; }
    flash(r.j.error || 'Could not sign.', 'bad', 9000); refresh(true);
  }
  async function doWithdraw() {
    const f = P.foot, q = (s) => f.querySelector(s), c = P.d.clearance || {}; P.busy = true;
    const r = await post('/clearance/withdraw', { job_id: P.id, clearance_ids: c.active_ids || (c.id ? [c.id] : []), all: P.d.status === 'disputed' || P.d.status === 'invalid', who: q('[data-n1]').value.trim(), reason: q('[data-reason]').value.trim() });
    if (!P) { poll(); return; } P.busy = false; P.step = 0; q('[data-reason]').value = '';
    if (r.ok) { flash('Clearance withdrawn.', 'ok'); await refresh(true); poll(); return; }
    if (r.status === 403) { P.denied = true; footSync(); return; }
    flash(r.j.error || 'Could not withdraw.', 'bad', 9000); refresh(true);
  }
  async function showDecodeList() {
    P.view = 'decode'; const dl = P.body.querySelector('.sf-dl'); P.body.querySelector('.sf-main').hidden = true; dl.hidden = false;
    const st = (dl.querySelector('[data-dst]') || {}).value || '';
    dl.innerHTML = '<p class="sf-st">Loading...</p>';
    let j; try { j = await api('/job/' + P.id + '/decode?limit=200' + (st ? '&state=' + st : '')); } catch (e) { dl.innerHTML = `<p class="sf-st" data-lv="bad">${esc(e.message)}</p>`; return; }
    const pill = (s) => `<span class="sf-pill" data-lv="${s === 'ok' ? 'ok' : s === 'failed' ? 'bad' : s === 'warn' || s === 'pending' || s === 'not_checked' ? 'warn' : ''}">${esc(String(s).replace('_', ' '))}</span>`;
    const fr = (x) => (x ? (x.state || '') + (x.msg ? ': ' + x.msg : '') : '');
    dl.innerHTML = `<div class="tools"><button type="button" class="btn" data-fk="dback" data-act="dback">Back to the clearance</button><label class="f">Show<select data-dst>${[['', 'All'], ['failed', 'Failed'], ['warn', 'With warnings'], ['not_checked', 'Not checked'], ['pending', 'Waiting']].map(([v, l]) => `<option value="${v}" ${v === st ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
      <p class="sf-lead">${esc(j.summary)}${j.sequences && j.sequences.clips ? ' ' + j.sequences.clips + ' frame sequences checked on first and last frame.' : ''}${j.power && j.power.waiting ? ' ' + esc(j.power.why || 'Waiting for power.') : ''}</p>
      <table><tr><th>Clip</th><th>State</th><th>First frame</th><th>Last frame</th><th>Message</th></tr>${(j.clips || []).map((c) => `<tr><td class="mono">${esc(String(c.rel).split('/').pop())}</td><td>${pill(c.state)}</td><td>${esc(fr(c.first))}</td><td>${esc(fr(c.last))}</td><td>${esc(c.message || c.why || '')}</td></tr>`).join('') || '<tr><td colspan="5">Nothing in this list.</td></tr>'}</table>`;
    const b = dl.querySelector('[data-fk="dback"]'); if (b) b.focus();
  }
  function backToMain() { P.view = 'main'; P.body.querySelector('.sf-main').hidden = false; P.body.querySelector('.sf-dl').hidden = true; const b = P.body.querySelector('[data-fk="dlist"]'); if (b) b.focus(); }
  function onBodyClick(e) {
    const b = e.target.closest('[data-act],[data-skip]'); if (!b || !P) return;
    if (b.dataset.skip) { P.skip.has(b.dataset.skip) ? P.skip.delete(b.dataset.skip) : P.skip.add(b.dataset.skip); P.step = 0; render(); return; }
    const a = b.dataset.act, id = P.id;
    if (a === 'dlist') return showDecodeList();
    if (a === 'dback') return backToMain();
    if (a === 'jump') { const to = { decode: 'decode', copies: 'copies', gaps: 'gaps', gap: 'gaps', sound: 'sound', identity: 'top' }[b.dataset.to] || b.dataset.to; const el = P.body.querySelector(`[data-sec="${to}"]`); if (el) { el.scrollIntoView({ block: 'start', behavior: 'auto' }); } return; }
    if (a === 'explain') { P.sel = P.sel === b.dataset.gid ? null : b.dataset.gid; P.exNote = ''; render(); const i = P.body.querySelector('[data-exn]'); if (i && P.sel) i.focus(); return; }
    if (a === 'reopen') { P.sel = P.sel === 'r' + b.dataset.gid ? null : 'r' + b.dataset.gid; P.exNote = ''; render(); return; }
    if (a === 'excancel') { P.sel = null; render(); return; }
    if (a === 'qpick') { P.exNote = b.dataset.q; const i = P.body.querySelector('[data-exn]'); if (i) { i.value = P.exNote; i.focus(); } syncSeq(); return; }       /* a quick reason prefills the field; it still counts as the typed reason */
    if (a === 'exsave') return saveExplain();
    if (a === 'syshow') { P.dr.close(); show('library').then(() => { const q = $('#lq'); if (q) { q.value = b.dataset.q; q.dispatchEvent(new Event('input', { bubbles: true })); } }); return; }
    if (a === 'sreport') { if (window.DITLinks) DITLinks.openPage('/api/sync/report?job_id=' + id + '&fmt=html'); return; }
    if (a === 'recheck') { post('/clearance/' + id + '/recheck-card', {}).then((r) => { if (!r.ok) flash(r.j.error || 'Could not start the card check.', 'bad'); else refresh(true); }); return; }
    if (a === 'reverify') { b.disabled = true; P.msg.copies = 'Reading every file again on the connected copies...'; render(); post('/reverify', { job_ids: [id] }).then((r) => { if (!P) return; P.msg.copies = r.ok ? `Checked ${r.j.checked != null ? r.j.checked : ''} files${(r.j.bad || []).length ? ': ' + r.j.bad.length + ' problem(s)' : ': all match the recorded checksums'}${(r.j.missing || []).length ? ' · ' + r.j.missing.join('; ') : ''}.` : (r.j.error || 'Could not check.'); render(); refresh(true); poll(); }); return; }
    if (a === 'drecheck' || a === 'dnow') { post('/job/' + id + '/decode/recheck', a === 'dnow' ? { override_power: true } : {}).then((r) => { if (!P) return; P.msg.decode = r.ok ? (r.j.waiting || (r.j.queued ? `Checking ${r.j.queued} clip${r.j.queued === 1 ? '' : 's'} again...` : 'Nothing to check again.')) : (r.j.error || 'Could not start.'); render(); refresh(true); }); return; }
  }
  async function saveExplain() {
    const d = P.d, who = P.exWho.trim(), note = P.exNote.trim();
    const isSeq = ((d.gaps || {}).open || []).some((o) => o.id === P.sel && o.kind === 'title');
    if (isSeq && note.length < 3) { P.msg.gaps = 'Type why the sequence broke to dismiss'; render(); return; }
    if (who.length < 2 || note.length < 3) { P.msg.gaps = 'Add your name and a few words about what happened.'; render(); return; }
    const open = ((d.gaps || {}).open || []).find((o) => o.id === P.sel), rid = P.sel && P.sel[0] === 'r' ? +P.sel.slice(1) : null;
    let r;
    if (rid) r = await post('/gaps/reopen', { id: rid, who, note });
    else { const j = jobOf(P.id), pid = (j && j.project_id) || (S.st.project && S.st.project.id); r = await post('/gaps/explain', { project_id: pid, camera_label: (d.card || {}).camera || '', scope: open.kind || 'clip', keys: open.keys, title: String(open.text).split(' (')[0].slice(0, 120), who, note }); }
    if (!P) return;                                                  /* the drawer was closed while the answer was on its way */
    P.msg.gaps = r.ok ? (rid ? 'Reopened.' : 'Saved. The gap now shows as explained, with your name and note.') : (r.j.error || 'Could not save.');
    if (r.ok) { P.sel = null; P.exNote = ''; try { localStorage.setItem('dit-exwho', who); } catch (e) {} }
    render(); refresh(true); loadExplained(); poll();
  }
  /* the card panel lists only open gaps; the gaps already explained that touch this card come from the gap report, so a wrong explanation can be reopened here */
  async function loadExplained() {
    if (!P) return; const d = P.d, j = jobOf(P.id), pid = (j && j.project_id) || (S.st.project && S.st.project.id); if (!pid) return;
    try {
      const g = await api('/gaps?project=' + pid), lab = (d.card || {}).label, cam = (d.card || {}).camera;
      if (!P) return;
      P.exp = g.cameras.filter((c) => c.label === cam).flatMap((c) => (c.clip_gaps || []).concat(c.reel_gaps || [], c.title_gaps || [])).filter((x) => x.explained && (x.touches_cards || []).includes(lab)).map((x) => ({ id: x.explained.id, text: x.text, who: x.explained.who, note: x.explained.note }));
      P.sigs.gaps = null; setSec('gaps', gapsHtml(P.d));
    } catch (e) {}
  }
  async function open(jobId, sec) {
    let d; try { d = await api('/clearance/' + jobId); } catch (e) { toast(e.message, 5000); return; }
    if (P) { P.dr.close(true); }
    const job = jobOf(jobId) || {}, c = d.card || {};
    const remembered = (() => { try { return localStorage.getItem('dit-exwho') || ''; } catch (e) { return ''; } })();
    P = { id: jobId, d, seen: new Set(), skip: new Set(), step: 0, view: 'main', sel: null, sigs: {}, msg: {}, busy: false, exWho: remembered, exNote: '', n1Touched: false, flash: null, mode: 'sign' };
    const dr = KIT.drawer({ title: 'Clearance: ' + [c.label, c.camera].filter(Boolean).join(' · '), sub: esc([c.day, (c.files != null ? c.files + ' files' : ''), c.bytes != null ? fb(c.bytes) : ''].filter(Boolean).join(' · ')), foot: footHtml(),
      html: `<div class="sf-body" data-sf-body><div class="sf-main">${SECS.map(([n]) => `<section class="sf-sec" data-sec="${n}" ${n === 'top' ? 'style="border:0;background:none;padding:0"' : ''}></section>`).join('')}</div><div class="sf-dl" hidden></div></div>`,
      onclose: () => { const o = P; if (o) { clearInterval(o.timer); clearTimeout(o.ft); P = null; const t = $(`[data-a="clearance"][data-id="${o.id}"]`), ae = document.activeElement; if (t && (ae === document.body || o.root.contains(ae))) t.focus(); } } });
    P.dr = dr; P.root = dr.el; P.body = dr.el.querySelector('.sf-body'); P.scroller = dr.el.querySelector('.drw-body'); P.foot = dr.el.querySelector('footer');
    P.body.addEventListener('click', onBodyClick);
    P.body.addEventListener('change', (e) => { const w = e.target.closest('[data-seen]'); if (!w) return; w.checked ? P.seen.add(w.dataset.seen) : P.seen.delete(w.dataset.seen); P.step = 0; footSync(); });
    P.body.addEventListener('input', (e) => { if (e.target.matches('[data-exw]')) P.exWho = e.target.value; if (e.target.matches('[data-exn]')) { P.exNote = e.target.value; syncSeq(); } });
    P.body.addEventListener('change', (e) => { const s = e.target.closest('[data-dst]'); if (s) showDecodeList(); });
    const f = P.foot;
    f.addEventListener('input', (e) => { if (e.target.matches('[data-n1]')) P.n1Touched = true; if (P.mode === 'sign') P.step = 0; P.flash = null; footSync(); });
    f.querySelector('[data-x]').addEventListener('click', () => dr.close());
    f.querySelector('[data-back]').addEventListener('click', () => { P.step = 0; footSync(); });
    f.querySelector('[data-go]').addEventListener('click', () => {
      if (P.mode === 'sign') { if (!P.step) { P.step = 1; footSync(); return; } doSign(); return; }
      if (!P.step) { P.step = 1; footSync(); f.querySelector('[data-reason]').focus(); return; } doWithdraw();
    });
    adopt(d); loadExplained(); P.timer = setInterval(() => refresh(), (d.card_recheck && d.card_recheck.state === 'checking') ? 1200 : 3000);
    if (sec) { const el = P.body.querySelector(`[data-sec="${sec}"]`); if (el) el.scrollIntoView({ block: 'start', behavior: 'auto' }); }
    else { const n = P.foot.querySelector('[data-n1]'); n.focus(); }
  }
  document.addEventListener('click', (e) => { const b = e.target.closest && e.target.closest('[data-a="clearance"]'); if (b && !b.disabled) { e.preventDefault(); open(+b.dataset.id, b.dataset.sec); } });

  /* ================= day close ================= */
  async function beforeClose(dayId) {
    let c; try { c = await api('/day/' + dayId + '/closing'); } catch (e) { return true; }
    const nc = (c.not_cleared || []), un = (c.unfinished || []), df = (c.decode_failed || []);
    if (!nc.length && !un.length && !df.length && !c.gaps_open && !(c.gaps_unexplained_cards || []).length) return true;
    const name = (x) => esc([x.camera, x.card].filter(Boolean).join(' · ') || 'card ' + x.job);
    const html = `<div class="sf-close"><p class="muted">${esc(T.dayNote)} ${c.verified != null ? `${c.cleared || 0} of ${c.verified} verified cards are cleared to format in the camera.` : ''}</p>
      ${un.length ? `<h3>Still running (${un.length})</h3><ul>${un.map((x) => `<li>${name(x)} · ${esc(x.state || '')}</li>`).join('')}</ul>` : ''}
      ${nc.length ? `<h3>Not cleared to format in the camera (${nc.length})</h3><ul>${nc.map((x) => `<li>${name(x)} · ${esc(String(x.status || 'none').replace('none', 'not signed'))}</li>`).join('')}</ul>` : ''}
      ${df.length ? `<h3>Decode check failed</h3><ul>${df.map((x) => `<li>${esc(x.card || 'card ' + x.job)} · ${x.failed} clip${x.failed === 1 ? '' : 's'}</li>`).join('')}</ul>` : ''}
      ${c.gaps_open ? `<h3>Gaps still open</h3><ul><li>${c.gaps_open} open${(c.gaps_unexplained_cards || []).length ? ' · cards: ' + esc(c.gaps_unexplained_cards.join(', ')) : ''}</li></ul>` : ''}
      <div class="dlg-foot"><button type="button" class="btn" data-sfc="no">Not now</button><button type="button" class="btn pri" data-sfc="go">Close the day</button></div></div>`;
    return new Promise((res) => {
      let done = false; const fin = (v) => { if (!done) { done = true; res(v); } };
      const d = KIT.dialog({ title: 'Before you close this day', html, onclose: () => fin(false) });
      d.el.addEventListener('click', (ev) => { const b = ev.target.closest('[data-sfc]'); if (!b) return; fin(b.dataset.sfc === 'go'); d.close(); });
    });
  }

  /* ================= Reports: the gaps panel ================= */
  async function gapsPanel() {
    const cur = S.st && S.st.project; if (!cur) return;
    const host = document.createElement('div'); host.id = 'sf-gaps-host';
    host.innerHTML = `<h2 class="sec">Missing clips, reels and cards</h2><div class="panel" id="sf-gaps"><div class="row"><div class="sf-seg" role="group" aria-label="Show gaps">${[['open', 'Open'], ['explained', 'Explained'], ['all', 'All']].map(([k, l]) => `<button type="button" class="btn" data-gf="${k}" aria-pressed="${k === 'open'}">${l}</button>`).join('')}</div><span class="muted small" data-gsum></span></div><div class="sf-msg"><div class="note" data-gmsg hidden role="status"></div></div><div data-gtab></div><div class="sf-edit" data-gedit><span class="muted">${esc(T.noGap)}</span></div></div>`;
    $('#main').appendChild(host);
    const G = { f: 'open', sel: null, d: null, who: (() => { try { return localStorage.getItem('dit-exwho') || ''; } catch (e) { return ''; } })(), note: '' };
    const say = (t, bad) => { const m = $('[data-gmsg]', host); m.hidden = !t; m.className = 'note ' + (bad ? 'bad' : 'ok'); m.textContent = t || ''; };
    const rowsOf = (cam) => {
      const out = [];
      (cam.clip_gaps || []).forEach((g) => out.push({ id: g.id, cam: cam.label, kind: 'clip', text: g.text, cards: (g.touches_cards || []).join(', '), keys: g.keys, open: !!(g.open_keys || []).length, ex: g.explained, title: g.from ? (g.from === g.to ? g.from : g.from + ' to ' + g.to) : '' }));
      (cam.reel_gaps || []).forEach((g) => out.push({ id: g.id, cam: cam.label, kind: 'reel', text: g.text, cards: (g.touches_cards || []).join(', '), keys: g.keys, open: !!(g.open_keys || []).length, ex: g.explained, title: g.from ? g.from + (g.to && g.to !== g.from ? ' to ' + g.to : '') : '' }));
      (cam.title_gaps || []).forEach((g) => out.push({ id: g.id, cam: cam.label, kind: 'title', text: g.text, cards: (g.touches_cards || []).join(', '), keys: g.keys, open: !!(g.open_keys || []).length, ex: g.explained, title: g.from ? g.from + (g.to && g.to !== g.from ? ' to ' + g.to : '') : '' }));
      return out;
    };
    const qpHtml = () => `<div class="row sf-qp" role="group" aria-label="Quick reasons">${SEQ_PICKS.map((q) => `<button type="button" class="btn" data-gq="${esc(q)}">${esc(q)}</button>`).join('')}</div>`;
    const syncG = () => { const s = $('[data-gs]', host), h = $('[data-ghint]', host); if (!s || !h) return; const ok = G.note.trim().length >= 3; s.disabled = !ok; h.hidden = ok; };
    /* the table and the editor are rewritten on every change: keyboard focus goes back to the same Explain / Reopen button (or the row's button the editor belonged to) afterwards */
    const gxBtn = (id) => (id == null ? null : $(`[data-gx="${CSS.escape(String(id))}"]`, host));
    const focusGx = (id) => { const b = gxBtn(id) || $('[data-gx]', host) || $('[data-gf][aria-pressed="true"]', host); if (b) b.focus({ preventScroll: true }); };
    function paint() {
      const ae = document.activeElement, keep = ae && host.contains(ae) && ae.dataset ? (ae.dataset.gx != null ? ae.dataset.gx : null) : null;
      paintGaps();
      if (keep != null) { const b = gxBtn(keep); if (b) b.focus({ preventScroll: true }); }
    }
    function paintGaps() {
      const d = G.d; if (!d) return; let n = 0;
      const sel = (r) => (r.open ? G.f !== 'explained' : G.f !== 'open');
      const body = d.cameras.map((cam) => {
        const rs = rowsOf(cam).filter(sel), exp = cam.expected_cards;
        const info = [];
        if (exp && (exp.missing || []).length) info.push(`<tr><td>${esc(cam.label)}</td><td>Expected cards not offloaded yet: ${esc(exp.missing.join(', '))}</td><td>${esc((exp.arrived || []).join(', '))}</td><td>${(exp.explained || []).length ? 'partly explained' : 'open'}</td><td></td></tr>`);
        if (cam.unparsed && cam.unparsed.count) info.push(`<tr><td>${esc(cam.label)}</td><td>${cam.unparsed.count} file names were not understood, so they were not checked for gaps.</td><td></td><td>information</td><td></td></tr>`);
        n += rs.length;
        const tr = rs.map((r) => `<tr class="${G.sel === r.id ? 'sel' : ''}"><td>${esc(r.cam)}</td><td>${esc(r.text)}${r.ex ? `<br><span class="muted">Explained by ${esc(r.ex.who || '')}${r.ex.note ? ': ' + esc(r.ex.note) : ''}</span>` : ''}</td><td>${esc(r.cards)}</td><td>${r.open ? 'open' : 'explained'}</td><td><button type="button" class="btn" data-gx="${esc(r.id)}" aria-pressed="${G.sel === r.id}" aria-label="${r.open ? 'Explain' : 'Reopen'} gap: ${esc(String(r.text).slice(0, 90))}" style="min-width:96px">${r.open ? 'Explain' : 'Reopen'}</button></td></tr>`).join('');
        return tr + info.join('');
      }).join('');
      $('[data-gtab]', host).innerHTML = `<table class="sf-gt"><tr><th>Camera</th><th>What</th><th>Cards</th><th>Status</th><th></th></tr>${body || '<tr><td colspan="5">Nothing in this list.</td></tr>'}</table>`;
      $('[data-gsum]', host).textContent = `${d.totals.open} open · ${d.totals.explained} explained · ${d.totals.unparsed} file names not understood`;
      const row = G.sel && d.cameras.flatMap(rowsOf).find((r) => r.id === G.sel), ed = $('[data-gedit]', host);
      const sq = !!(row && row.open && row.kind === 'title'), noWhy = sq && G.note.trim().length < 3;
      ed.innerHTML = row ? `<b>${row.open ? 'Explaining: ' : 'Reopen: '}</b><span class="small">${esc(row.text)}</span><div class="row"><label class="f">Your name<input data-gw value="${esc(G.who)}" maxlength="60"></label><label class="f">${row.open ? (sq ? 'Why did the sequence break?' : 'What happened') : 'Why reopen'}<input data-gn value="${esc(G.note)}" maxlength="500"></label></div>${sq ? qpHtml() : ''}<div class="row"><button type="button" class="btn pri" data-gs ${noWhy ? 'disabled' : ''}>${row.open ? (sq ? 'Dismiss with this reason' : 'Save explanation') : 'Reopen the gap'}</button><button type="button" class="btn" data-gc>Cancel</button>${sq ? `<span class="muted small" data-ghint ${noWhy ? '' : 'hidden'}>Type why the sequence broke to dismiss</span>` : ''}</div>` : `<span class="muted">${esc(T.noGap)}</span>`;
    }
    async function load() { G.d = await api('/gaps?project=' + cur.id); paint(); }
    host.addEventListener('click', async (e) => {
      const f = e.target.closest('[data-gf]'); if (f) { G.f = f.dataset.gf; $$('[data-gf]', host).forEach((b) => b.setAttribute('aria-pressed', String(b === f))); paint(); return; }
      const x = e.target.closest('[data-gx]'); if (x) { G.sel = G.sel === x.dataset.gx ? null : x.dataset.gx; G.note = ''; paint(); const i = $('[data-gn]', host); if (i && G.sel) { i.focus({ preventScroll: true }); i.scrollIntoView({ block: 'nearest' }); } else focusGx(x.dataset.gx); return; }
      const q = e.target.closest('[data-gq]'); if (q) { G.note = q.dataset.gq; const i = $('[data-gn]', host); if (i) { i.value = G.note; i.focus({ preventScroll: true }); } syncG(); return; }
      if (e.target.closest('[data-gc]')) { const was = G.sel; G.sel = null; paint(); focusGx(was); return; }
      if (e.target.closest('[data-gs]')) {
        const row = G.d.cameras.flatMap(rowsOf).find((r) => r.id === G.sel); if (!row) return;
        if (G.who.trim().length < 2 || G.note.trim().length < 3) return say('Add your name and a few words about what happened.', true);
        const cam = G.d.cameras.find((c) => c.label === row.cam);
        const r = row.open ? await post('/gaps/explain', { project_id: cur.id, camera_label: row.cam, scope: row.kind, keys: row.keys, title: row.title || String(row.text).slice(0, 120), who: G.who.trim(), note: G.note.trim() }) : await post('/gaps/reopen', { id: (row.ex || {}).id, who: G.who.trim(), note: G.note.trim() });
        if (!r.ok) return say(r.j.error || 'Could not save.', true);
        try { localStorage.setItem('dit-exwho', G.who.trim()); } catch (er) {}
        const was = G.sel; G.sel = null; G.note = ''; say(row.open ? 'Saved. The gap shows as explained, with your name and note.' : 'Reopened.'); await load(); focusGx(was); poll();
      }
    });
    host.addEventListener('input', (e) => { if (e.target.matches('[data-gw]')) G.who = e.target.value; if (e.target.matches('[data-gn]')) { G.note = e.target.value; syncG(); } });
    await load();
  }

  /* ================= Setup: cards expected on a shooting day, counter per camera ================= */
  async function cardsPanel() {
    const cur = S.st && S.st.project; if (!cur) return;
    const det = await api('/project/' + cur.id); const days = det.days || [];
    const host = document.createElement('div'); host.id = 'sf-cards-host';
    host.innerHTML = `<h2 class="sec">Cards expected on a shooting day (information only)</h2><div class="panel"><div class="row"><label class="f">Shooting day<select id="sf-day-sel">${days.map((d) => `<option value="${d.id}" data-n="${d.cards}">D${String(d.n).padStart(2, '0')} ${esc(d.date)}</option>`).join('') || '<option value="">none yet</option>'}</select></label></div>
      <div data-cwrap></div><div class="sf-msg"><div class="note" data-cmsg role="status" aria-live="polite" hidden></div></div>
      <details class="sec2"><summary>Advanced: how a camera counts its clips</summary><div class="row">${(det.cameras || []).map((c) => `<label class="f">${esc(c.label)}<select data-counter="${c.id}"><option value="">Auto (looks at the cards and decides)</option><option value="per_card">Per card</option><option value="continuous">Continues across cards</option></select></label>`).join('') || '<span class="muted">No camera yet.</span>'}</div><p class="muted small">Auto looks at the cards and decides. Only change this if a camera numbers its clips differently.</p></details></div>`;
    $('#main').appendChild(host);
    const msg = (t, bad) => { const m = $('[data-cmsg]', host); m.hidden = !t; m.className = 'note ' + (bad ? 'bad' : 'ok'); m.textContent = t || ''; };
    let labels = [];
    const known = [...new Set((det.cards || []).map((c) => (c.card_label || '').toUpperCase()).concat([].concat(S.st.cards || [], S.st.recent_jobs || []).filter((c) => c.job_id && c.project_id === cur.id).map((c) => (c.card_label || '').toUpperCase())).filter(Boolean))].sort();
    const sel = $('#sf-day-sel', host), wrap = $('[data-cwrap]', host);
    async function loadDay() {
      const id = sel.value; if (!id) { wrap.innerHTML = `<p class="muted">${esc(T.cardsLater)}</p>`; return; }
      const n = +sel.selectedOptions[0].dataset.n;
      if (!n) { wrap.innerHTML = `<p class="muted">${esc(T.cardsLater)}</p>`; msg(''); return; }
      const j = await api(`/expect?scope=day&id=${id}`); labels = ((j.set_here || {}).card_labels || []).map(String);
      paint();
      let seen = ''; try { seen = localStorage.getItem('dit-cards-note') || ''; } catch (e) { seen = '1'; }       /* blocked storage: skip the one-time note, never fail the panel */
      if (!seen) { msg(T.cardsNote); try { localStorage.setItem('dit-cards-note', '1'); } catch (e) {} }
    }
    function paint() {
      const all = [...new Set([...known, ...labels])];
      wrap.innerHTML = `<div class="sf-chipset" role="group" aria-label="Cards expected on this day">${all.map((l) => `<button type="button" class="btn" data-cl="${esc(l)}" aria-pressed="${labels.includes(l)}">${esc(l)}</button>`).join('') || '<span class="muted">No cards registered yet. Add the first below.</span>'}</div>
        <div class="row"><label class="f">Add a card<input data-cadd size="8" placeholder="A04" maxlength="40"></label><button type="button" class="btn" data-cplus>Add</button><button type="button" class="btn" data-cyest>Same as yesterday</button><button type="button" class="btn pri" data-csave ${S.ro ? 'disabled' : ''}>Save for this day</button></div>`;
    }
    wrap.addEventListener('click', async (e) => {
      const c = e.target.closest('[data-cl]'); if (c) { const l = c.dataset.cl; labels = labels.includes(l) ? labels.filter((x) => x !== l) : labels.concat(l); c.setAttribute('aria-pressed', String(labels.includes(l))); return; }
      if (e.target.closest('[data-cplus]')) { const i = $('[data-cadd]', wrap), v = i.value.trim().toUpperCase(); if (v && !labels.includes(v)) { labels.push(v); if (!known.includes(v)) known.push(v); paint(); $('[data-cadd]', wrap).focus(); } return; }
      if (e.target.closest('[data-cyest]')) {
        const i = [...sel.options].findIndex((o) => o.value === sel.value), prev = sel.options[i + 1]; if (!prev) return msg('There is no earlier day.', true);
        const j = await api(`/expect?scope=day&id=${prev.value}`); labels = ((j.set_here || {}).card_labels || []).map(String); paint(); msg('Copied from ' + prev.textContent + '. Press Save to keep it.'); return;
      }
      if (e.target.closest('[data-csave]')) { const r = await post('/expect', { scope: 'day', id: +sel.value, settings: { card_labels: labels }, merge: true }); msg(r.ok ? 'Saved. A card on this list that has not arrived is shown as missing.' : (r.j.error || 'Could not save.'), !r.ok); }
    });
    sel.addEventListener('change', loadDay);
    $$('[data-counter]', host).forEach(async (s) => {
      try { const j = await api(`/expect?scope=camera&id=${s.dataset.counter}`); s.value = (j.set_here || {}).counter || ''; } catch (e) {}
      s.addEventListener('change', async () => { const r = await post('/expect', { scope: 'camera', id: +s.dataset.counter, settings: { counter: s.value }, merge: true }); msg(r.ok ? 'Saved.' : (r.j.error || 'Could not save.'), !r.ok); });
    });
    await loadDay();
  }

  if (typeof VIEWS !== 'undefined') {
    const r0 = VIEWS.reports;
    VIEWS.reports = async () => { await r0(); await gapsPanel().catch((e) => { console.error(e); }); };
  }
  window.DITSafety = { tile, patchTile, replug, dayChip, open, beforeClose, chipsHtml, cardsPanel };
})();
