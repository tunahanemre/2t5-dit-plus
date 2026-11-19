'use strict';
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { view: 'offload', st: null, ro: false, det: new Set(), form: null, order: [], dragging: false, sig: new Map(), okAt: 0, down: false };
try { S.order = JSON.parse(localStorage.getItem('dit-order') || '[]'); S.det = new Set(JSON.parse(localStorage.getItem('dit-det') || '[]')); S.view = localStorage.getItem('dit-view') || 'offload'; } catch (e) {}
/* follow-up (his 20:53): the order of the tiles in Cards and drives is kept per user per Mac in the layout store (never replicated); the browser copy is only the first paint */
const saveTiles = () => { try { if (window.DITLayout) DITLayout.set('tiles', S.order); } catch (e) {} };
const save = () => { try { localStorage.setItem('dit-order', JSON.stringify(S.order)); localStorage.setItem('dit-det', JSON.stringify([...S.det])); localStorage.setItem('dit-view', S.view); } catch (e) {} };
const fb = (n) => { n = +n || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return (i ? n.toFixed(n < 10 ? 2 : 1) : n) + ' ' + u[i]; };
const eta = (s) => s == null ? '' : s < 90 ? s + ' s' : Math.round(s / 60) + ' min';
const CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
async function api(path, body) {
  /* INSTANT: an action asks for the fresh state WITH its answer (X-DIT-Want-State); the page paints it at once instead of waiting for its next poll (server.py _state_build) */
  const r = await fetch('/api' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-DIT-Want-State': '1' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 403) { S.ro = true; $('#rob').hidden = false; } const er = new Error(j.error || r.statusText); er.canForce = !!j.can_force; er.confirm = j.confirm || ''; er.confirmLabel = j.confirm_label || ''; throw er; }
  if (j && j._state) { const st = j._state, tg = j._state_etag; delete j._state; delete j._state_etag; await pushState(st, 'post', tg); }
  return j;
}
/* A refusal his own second step overrules (the server says so: confirm = the flag to send again, or can_force) is never a bare error: the message stays in the page with ONE button that sends the same request again with that flag. No native dialog. */
const act = async (path, body, msg) => {
  try { const r = await api(path, body || {}); if (msg) toast(msg); await poll(); return r; }
  catch (e) {
    const flag = e.confirm || (e.canForce ? 'force' : '');
    if (flag && !S.ro) { askMsg(e.message, e.confirmLabel || 'Do it anyway', async () => { await api(path, { ...(body || {}), [flag]: true }); await poll(); }, msg || 'Done'); return; }
    toast(e.message, 5000);
  }
};
function askMsg(text, label, fn, done) {
  const u = $('#undo'); clearTimeout(tt); $('#toast').classList.remove('on'); $('#toast').style.marginBottom = '';
  u.hidden = false; u.innerHTML = `<span>${esc(text)}</span><button type="button" id="undo-go" data-ask>${esc(label)}</button><button type="button" id="undo-x" aria-label="Dismiss">&times;</button>`;
  clearTimeout(ut); ut = setTimeout(() => { u.hidden = true; }, 30000);
  $('#undo-x').onclick = () => { u.hidden = true; };
  $('#undo-go').onclick = async () => { u.hidden = true; try { await fn(); toast(done || 'Done'); } catch (e) { toast(e.message, 5000); } };
}

/* ONE message at a time, bottom-left (full width on a phone): a new message replaces the old one. Plain message = toast; with a way back = undoMsg. */
let tt, ut;
function toast(m, ms = 2500) { const u = $('#undo'); const t = $('#toast'); t.style.marginBottom = u.hidden ? '' : '56px'; t.textContent = m; t.classList.add('on'); clearTimeout(tt); tt = setTimeout(() => t.classList.remove('on'), ms); }   /* an open Undo is never hidden by another message: the message sits above it (audit N9) */
function undoMsg(text, fn, done, ms = 10000) {
  const u = $('#undo'); clearTimeout(tt); $('#toast').classList.remove('on'); $('#toast').style.marginBottom = '';
  u.hidden = false; u.innerHTML = `<span>${esc(text)}</span><button type="button" id="undo-go">Undo</button><button type="button" id="undo-x" aria-label="Dismiss">&times;</button>`;
  clearTimeout(ut); ut = setTimeout(() => { u.hidden = true; }, ms);      /* stays until dismissed, used, replaced by the next Undo, or 10 s */
  $('#undo-x').onclick = () => { u.hidden = true; };
  $('#undo-go').onclick = async () => { u.hidden = true; try { await fn(); toast(done || 'Undone'); } catch (e) { toast('Could not undo: ' + e.message, 5000); } };
}
/* delete that is soft on the server: Undo calls its restore route */
const undoBar = (text, undoPath) => undoMsg(text, async () => { await api(undoPath, {}); await poll(); show(S.view); }, 'Restored');
const delBtn = (kind, id, label) => (S.st && S.st.dual && !S.ro) ? `<button class="btn dng" data-a="del${kind}" data-id="${id}" data-label="${esc(label)}">Delete</button>` : '';
async function deletedList(kind) {
  if (!(S.st && S.st.dual)) return '';
  const d = await api('/trash').catch(() => ({ projects: [], reports: [] }));
  const projs = kind === 'reports' ? [] : (d.projects || []);
  const reps = kind === 'projects' ? [] : (d.reports || []);
  if (!projs.length && !reps.length) return '';
  return `<h2 class="sec">Deleted (can be restored)</h2><div class="panel">${projs.map((p) => `<div class="row"><span>Project ${esc(p.name)} · deleted ${esc(deletedWhen(p.deleted_at))}<span class="muted small" data-del-note> Its offloads are hidden until you restore it.${p.unfinished_visible > 0 ? ' ' + p.unfinished_visible + (p.unfinished_visible === 1 ? ' unfinished offload is' : ' unfinished offloads are') + ' still shown.' : ''}</span></span>${S.ro ? '' : `<button class="btn" data-a="undoproject" data-id="${p.id}">Restore</button>`}</div>`).join('')}${reps.map((r) => `<div class="row"><span>Report ${esc(r.level)} ${esc(r.ref)} r${r.rev} (${esc(r.fmts)}) · deleted ${esc(r.deleted_at)}</span>${S.ro ? '' : `<button class="btn" data-a="undoreport" data-id="${r.id}">Restore</button>`}</div>`).join('')}</div>`;
}

/* camera color: "Cam A" -> A. Carried as a small square swatch (.sw.cam-A), never as a one-sided stripe. */
const camLetter = (s) => { const m = /cam(?:era)?\s*([A-Z])\b/i.exec(s || ''); return m ? m[1].toUpperCase() : ''; };
/* the one calm "Detected" line (camera profile): blue information when the pattern is unknown, never an alarm. A field the server does not send renders nothing. */
function detectedHtml(d, family) {
  if (!d || !d.line) return '';
  const txt = String(d.line).replace(/^Detected:?\s*/i, '');
  const snd = /sound|recorder|audio/i.test((family || '') + ' ' + txt);        /* a sound recorder card is not an "unknown camera" (review ux-shoot-day-06) */
  return `<div class="detected ${d.unknown ? 'info' : ''}" title="${esc((d.evidence || []).join('; '))}"><span class="dt">${d.unknown ? (snd ? 'Sound recorder card' : 'Unknown camera pattern') : 'Detected'}</span><span>${esc(d.unknown ? (snd ? 'This looks like a sound recorder card. Copied exactly as it is; nothing is wrong.' : 'The folders do not match any camera we know. Copied exactly as they are; nothing is wrong.') : txt)}</span></div>`;
}

/* ---------- action cards ---------- */
/* one readable local format for any ISO stamp shown to a person: "11 Nov 2026, 12:50". A naive stamp is local time; a trailing Z is UTC and is converted. */
function localTs(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(Z)?/.exec(String(s || ''));
  if (!m) return String(s || '');
  const d = m[7] ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0))) : new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
  const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getDate()} ${MON[d.getMonth()]} ${d.getFullYear()}, ${p(d.getHours())}:${p(d.getMinutes())}`;
}
/* the evidence of a camera rule as small chips: "cards ✓ · fs ✓ · naming ? ..." (official doc and sample file = ✓, unverified = ?); the word is the tooltip */
function evChips(ev) {
  return Object.entries(ev || {}).map(([k, x]) => `<span class="evc ${x === 'unverified' ? 'ev-q' : 'ev-ok'}" title="${esc(k)}: ${esc(x)}">${esc(k)}&nbsp;${x === 'unverified' ? '?' : '✓'}</span>`).join(' ');
}
function cls(c) { return c.safe ? 'safe' : (c.state === 'one_copy' || c.state === 'attention' || c.state === 'mhl_error' || c.state === 'failed' || c.state === 'blocked') ? 'badc' : (c.state === 'paused' || c.state === 'waiting' || c.state === 'waiting_copy' || c.identity === 'unresolved') ? 'warnc' : ''; }
function copiesHtml(c) {
  return '<div class="copies">' + (c.copies || []).map((d) => {
    const ok = d.state === 'complete', bad = d.state === 'failed' || d.state === 'missing';
    return `<div class="cp ${ok ? 'ok' : bad ? 'warn' : ''}"><b>Copy ${esc(d.role)} ${ok ? 'verified' : esc(d.state)}</b>${esc(d.drive || 'no drive')}<br><span class="muted">${esc(d.reason || (ok ? (d.verified_files + ' files · MHL ' + (d.mhl_ok === 1 ? 'checked' : d.mhl_ok === 0 ? 'FAILED' : 'written')) : ''))}</span></div>`;
  }).join('') + '</div>';
}
/* a progress bar that a screen reader can read: role, value and a name (review a11y-phone-6). Only the milestones are announced (announce()), never every tick. */
const barA = (pct, label) => `role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(pct)}" aria-label="${esc(label)}"`;
function progHtml(c) {
  const p = c.progress;
  if (!p) return c.state === 'done' ? `<span class="bar ok" ${barA(100, 'Copy complete')}><i style="width:100%"></i></span>` : (c.state === 'queued' ? `<span class="bar" ${barA(0, 'Starting offload')}><i data-prog style="width:0%"></i></span>` : '');
  return `<div><span class="bar" ${barA(p.frac * 100, (p.phase || 'Copy') + ' progress')}><i data-prog style="width:${Math.round(p.frac * 100)}%"></i></span><div class="where" data-ptxt>${esc(p.phase)} · ${Math.round(p.frac * 100)}% · ${fb(p.speed)}/s${p.eta != null ? ' · about ' + eta(p.eta) : ''} · file ${p.files_done}/${p.files_total}</div></div>`;
}
function evidence(c) {
  const ev = (c.evidence || []);
  const rows = [['Identity', c.identity === 'unresolved' ? (c.copied ? 'copied, identity needs you' : 'not known yet (nothing copied)') : 'resolved'], ['Why', c.identity_reason], ['Decision', c.decision && c.decision.reason]].concat(ev.map((e) => [e.kind + ' / ' + e.field, e.value + ' (' + e.source + ')']));
  return `<details class="sec2" data-det="${esc(c.key)}"${S.det.has(c.key) ? ' open' : ''}><summary>Details</summary><dl class="kv">${rows.filter((r) => r[1]).map((r) => `<dt>${esc(r[0])}</dt><dd>${esc(r[1])}</dd>`).join('')}${window.DITFolders && c.card_info ? DITFolders.cardRows(c) : `<dt>Card</dt><dd>${esc(c.name)} ${c.serial ? '· ' + esc(c.serial) : ''} ${c.capacity ? '· ' + fb(c.capacity) : ''}</dd>`}<dt>Mounted</dt><dd>${c.read_only ? 'read-only' : 'read-write (could not be made read-only; it is only ever opened read-only)'}</dd></dl></details>`;
}
/* Eject with a short inline confirm (no native dialog): first click asks, second click ejects. The server refuses anything that is not safe. */
function ejectBtn(key, mount, name, label, ask) {
  if (S.ejectAsk === key) return `<span class="ejask" role="group" aria-label="Confirm eject"><b>${ask ? esc(ask) : 'Eject ' + esc(name) + '?'}</b><button class="btn pri" data-a="ejectgo" data-mount="${esc(mount)}" data-name="${esc(name)}">Eject</button><button class="btn" data-a="ejectno">Keep it in</button></span>`;
  return `<button class="btn" data-a="ejectask" data-key="${esc(key)}" title="Unmounts it so you can pull it out. Nothing is erased.">${label}</button>`;
}
const cardTitle = (c) => c.camera ? `${esc(c.camera)}${c.card_label ? ' · ' + esc(c.card_label) : ''}${c.roll ? ' · roll ' + esc(c.roll) : ''}` : esc(c.name);
/* inPanel = the tile is the body of the one Offload panel of its job (live.js): no heading of its own, the panel's header carries the name */
function cardCard(c, inPanel) {
  const title = cardTitle(c);
  const who = [c.operator, c.camera_model && c.camera_model.trim(), c.camera_code].filter(Boolean).join(' · ');
  const setup = !!(window.DITCardSetup && DITCardSetup.needs(c));
  const st = c.safe ? 'ok' : (c.unsafe || c.state === 'failed' || c.state === 'blocked') ? 'bad' : 'warn';
  let notes = '';
  if (c.state === 'one_copy') notes += `<div class="note bad"><b>One copy only. Not safe to eject or format yet.</b> ${esc(c.reason || '')} It completes by itself when the missing drive is plugged in.</div>`;
  if (c.state === 'mhl_error') notes += '<div class="note bad"><b>Do not format this card yet.</b> Both copies are verified. Only the MHL file needs redoing.</div>';
  else if (c.state === 'attention') notes += `<div class="note bad">${esc(c.reason || '')}</div>`;
  if (window.DITFolders && c.role_choice) notes += DITFolders.treeFail(c);                    /* Backup B could not create its folders: the Copy to A now / Wait for B question */
  if (c.state === 'waiting' && !setup) notes += `<div class="note warn" data-waiting><b>Waiting for a backup drive.</b> Nothing has been copied. ${(S.st && S.st.settings && S.st.settings.card_start === 'auto') ? 'It starts by itself when a backup drive is connected.' : 'Connect or choose a backup drive, then press Start offload.'}${(c.backup_choices || []).length ? ' Choose one below.' : ''}</div>`;
  if (c.state === 'paused' || c.state === 'blocked') notes += `<div class="note">${esc(c.reason || '')}</div>`;
  if (c.detected && c.detected.line) notes += detectedHtml(c.detected, c.family);
  if (c.identity === 'unresolved' && c.copied) {
    const why = String(c.identity_reason || '').trim().replace(/[^.!?]$/, '$&.');          /* a sentence always ends with a period (the old text ran into "Filed under") */
    notes += c.identity_offer
      ? `<div class="note"><b>Copied.</b> ${esc(c.identity_offer.label)} was detected from the card's own files; this project has no camera for it yet. Filed under _UNRESOLVED on both drives until you add it.</div>`
      : `<div class="note"><b>Copied, identity needs you.</b> ${esc(why)} Filed under _UNRESOLVED on both drives until you choose.</div>`;
  }
  if (c.auto_camera) notes += `<div class="note" data-auto-camera><b>${c.auto_camera.how === 'added' ? 'Added ' + esc(c.auto_camera.label) + ' as ' + esc(c.auto_camera.camera) + ' and filed this card under it.' : 'Filed this card under ' + esc(c.auto_camera.camera) + ' (' + esc(c.auto_camera.label) + ').'}</b>${S.ro ? '' : ` <button class="btn" data-a="undoauto" data-id="${c.job_id}">Undo</button>`}</div>`;
  /* the card-safety and sound-sync alert kinds live in the alerts drawer and in the tile's fixed row and chips: never as a note block (the tile must not grow or shrink when one is raised) */
  const TILE_QUIET = ['one_copy', 'no_drive', 'unresolved_identity', 'safe', 'decode_failed', 'decode_warn', 'clearance_withdrawn', 'clearance_invalid', 'gaps_open', 'gaps_at_close', 'sync_unmatched_picture', 'sync_unmatched_sound', 'sync_waiting', 'sync_sound_card', 'sync_drift', 'sync_tc_jam', 'sync_not_placed'];
  (c.alerts || []).filter((a) => !TILE_QUIET.includes(a.kind)).forEach((a) => { notes += `<div class="note ${a.level === 'bad' ? 'bad' : ''}">${esc(a.text)}</div>`; });
  if (window.DITSafety) notes += DITSafety.replug(c);
  const ac = c.already_copied;                                 /* warned and stopped; never a Start button on a card that is already copied and verified */
  if (ac) {
    notes += `<div class="note warn" data-already-copied role="alert"><b>Already copied.</b> ${esc(ac.text)}</div>`;
    if (!S.ro && S.againAsk === c.key) notes += `<div class="note" data-again-form><label>Why copy it again? <input type="text" class="again-reason" data-again-reason maxlength="200" aria-label="Reason for copying this card again" placeholder="a few words"></label> <button type="button" class="btn pri" data-a="againgo" data-key="${esc(c.key)}" data-drive-key="${esc(c.drive_key || '')}" data-mount="${esc(c.mount || '')}">Copy again</button> <button type="button" class="btn" data-a="againno">Cancel</button></div>`;
  }
  if (c.duplicate) notes += `<div class="note ${c.duplicate.unfinished ? 'warn' : ''}" data-duplicate><b>${esc(c.duplicate.text)}.</b> ${c.duplicate.unfinished && !c.duplicate.running ? 'It never finished, so it holds no verified copy of its own.' : ''}</div>`;
  if (c.partial_of) notes += `<div class="note" data-partial>${esc(c.partial_of.text)}</div>`;
  const decodePending = !!(c.decode && c.decode.pending > 0);
  const btn = [];
  if (!S.ro) {
    if (setup) {
      const ok = DITCardSetup.canStart(c);
      btn.push(`<button type="button" class="btn pri" data-a="startcard" data-drive-key="${esc(c.drive_key || '')}" data-mount="${esc(c.mount || '')}"${ok ? '' : ' disabled'}>Start offload</button>`);
    } else {
      if (c.state === 'running') btn.push(`<button class="btn" data-a="pause" data-id="${c.job_id}">Pause</button>`);
      if (c.job_id && ['paused', 'blocked', 'failed', 'one_copy', 'attention', 'mhl_error', 'waiting'].includes(c.state)) btn.push(`<button class="btn${c.state === 'mhl_error' ? ' pri' : ''}" data-a="retry" data-id="${c.job_id}">${c.state === 'mhl_error' ? 'Retry MHL' : 'Retry'}</button>`);
      if (c.can_resolve && c.identity_offer) btn.push(`<button class="btn pri" data-a="resolvedet" data-id="${c.job_id}">Add ${esc(c.identity_offer.label)} as ${esc(c.identity_offer.camera_label)} and file this card under it</button>`);
      if (c.can_resolve) btn.push(`<button class="btn${c.identity_offer ? '' : ' pri'}" data-a="resolve" data-id="${c.job_id}">Choose camera</button>`);
    }
  }
  if (c.job_id && !S.ro) btn.push(`<button class="btn" data-a="mkproxy" data-id="${c.job_id}" title="Make proxies or dailies of this card">Proxies</button>`);
  if (c.job_id) btn.push(`<button class="btn" data-a="jobreport" data-id="${c.job_id}">Report</button><button class="btn" data-a="joblog" data-id="${c.job_id}">Log</button>`);
  if (ac && !S.ro && S.againAsk !== c.key) btn.push(`<button type="button" class="btn" data-a="againask" data-key="${esc(c.key)}" title="Copies this card again as a new roll. You type why first.">Copy again</button>`);
  if (c.duplicate && c.duplicate.can_discard && !S.ro) btn.push(`<button type="button" class="btn bad" data-a="discarddup" data-id="${c.job_id}" title="Removes this copy from both drives, only after the original is checked file by file.">Remove this ${c.duplicate.unfinished ? 'unfinished ' : ''}duplicate</button>`);
  if ((c.safe || ac) && c.mount && !S.ro) btn.push(ejectBtn(c.key, c.mount, c.name, 'Eject card', decodePending && window.SAFE_T ? SAFE_T.decodeEjectAsk : ''));      /* the last step of the shoot day: only on a verified card (review ux-shoot-day-04) */
  const cl = camLetter(c.camera);
  const lbl = setup ? DITCardSetup.stateLine(c) : (c.label || '');
  const setupOrCopies = setup ? DITCardSetup.html(c) : (c.state === 'waiting' && !c.copied && window.DITChoosers ? DITChoosers.html(c) : (c.copies && c.copies.length ? copiesHtml(c) : ''));
  return `<article class="dc ${cls(c)}${inPanel ? ' in-panel' : ''}" data-key="${esc(c.key)}">${inPanel ? '' : `<h3><button class="grip" data-grip aria-label="Drag to reorder; Up and Down keys also move it"><i></i><i></i><i></i></button>${cl ? `<i class="sw lg cam-${cl}" title="Camera ${cl}"></i>` : ''}${title}<span class="chip">card</span>${delChip(c)}</h3>`}
  <div class="where">${esc(who)}${who ? ' · ' : ''}${esc(c.name)}${c.family ? ' · ' + esc(c.family) : ''}</div>${window.DITFolders ? DITFolders.cardLine(c) : ''}
  <div class="state ${c.safe ? 'safe' : st}">${c.safe ? CHECK + 'Verified: safe to eject' : esc(lbl)}</div>${progHtml(c)}${setup ? notes + setupOrCopies : setupOrCopies + (window.DITSafety ? DITSafety.tile(c) : '') + notes}${setup && window.DITSafety ? DITSafety.tile(c) : ''}${evidence(c)}
  <div class="foot"><span class="grow">${c.files != null ? c.files + ' files · ' + fb(c.bytes) : ''}</span>${btn.join('')}</div>${S.form && S.form.key === c.key ? resolveForm(c) : ''}</article>`;
}
function driveCard(c) {
  const free = c.free != null ? c.free : null, pct = c.capacity && free != null ? Math.round((1 - free / c.capacity) * 100) : null;
  const tone = c.state === 'Assigned' ? 'ok' : (c.state === 'Not attached' || c.state === 'Connected, not mounted' || c.state === 'Full' || c.state.startsWith('Belongs')) ? 'warn' : '';
  const btn = [];
  const tgtOff = c.target_allowed === false;                                    /* system drive: the server says it can never be a backup drive */
  if (!S.ro && c.attached && c.state.startsWith('Not proven')) btn.push(`<button class="btn" data-a="prepare" data-mount="${esc(c.mount)}"${tgtOff ? ' disabled' : ''}>Prepare drive</button>`);
  /* the next step after "Use as a backup drive": say which copy it is, right here (review ux-shoot-day-05) */
  const assignable = !S.ro && c.attached && c.state === 'Unassigned' && S.st && S.st.project;
  if (assignable) ['A', 'B'].forEach((r) => { const h = ((S.st.cards || []).find((x) => x.type === 'drive' && x.role === r && x.drive_id !== c.drive_id)); btn.push(`<button class="btn${h ? '' : ' pri'}" data-a="assigntile" data-id="${c.drive_id}" data-role="${r}" title="${h ? 'Replaces ' + esc(h.name) + ' as Copy ' + r : 'Offloads are copied onto this drive'}">Use as Copy ${r}${h ? ' (replaces ' + esc(h.name) + ')' : ''}</button>`); });
  if (!S.ro && c.mountable && c.mount_key) btn.push(`<button class="btn pri" data-a="mountdrive" data-key="${esc(c.mount_key)}" data-name="${esc(c.name)}" title="Mounts the drive so it can be used. Nothing is written to it.">Mount</button>`);      /* connected but not mounted: mounted only on his click */
  if (!S.ro && c.attached && c.mount && c.state !== 'Not attached') btn.push(ejectBtn(c.key, c.mount, c.name, 'Eject drive'));
  /* calc-layout: wide landscape card (dm = name + chips, ds = status, foot = actions), names on one line via nmHtml (layout.js) */
  return `<article class="dc dr drv" data-key="${esc(c.key)}" data-role="${esc(c.role || '')}"><div class="dm"><h3><button class="grip" data-grip aria-label="Drag to reorder"><i></i><i></i><i></i></button>${nmHtml(c.name)}<span class="dr-chips">${c.role ? `<span class="chip ok">Copy ${esc(c.role)}</span>` : ''}<span class="chip">drive</span></span></h3></div>
  <div class="ds">${c.state === 'Assigned' && c.role && pct != null ? '' : `<div class="state ${tone}">${esc(c.state)}</div>`}
  ${pct != null ? `<span class="bar ${pct > 90 ? 'warn' : ''}" ${barA(pct, 'Space used on ' + c.name)}><i style="width:${pct}%"></i></span><div class="where">${fb(free)} free of ${fb(c.capacity)}${c.days_left != null ? ` · about ${c.days_left} shooting day${c.days_left === 1 ? '' : 's'} left${c.days_estimate ? ' (estimate)' : ''}` : ''}</div>` : ''}
  ${assignable ? '<div class="note info">This drive is not used yet. Choose Copy A or Copy B and every offload is copied onto it.</div>' : (c.state === 'Unassigned' && !S.ro && c.attached ? '<div class="note info">Pick or create a project on the Project tab or in a card, then choose Copy A or Copy B for this drive.</div>' : '')}
  ${tgtOff ? `<div class="dv-block" role="note" data-tgt-why>${esc(c.target_blocked_why || 'This is a system drive, so it can never be a backup drive.')}</div>` : ''}
  ${c.state === 'Not attached' ? '<div class="note">Plug this drive in: it is assigned to the active project. Work that needs it waits or runs on the other copy.</div>' : ''}
  ${(c.other_projects || []).length ? `<div class="note">Belongs to ${esc(c.other_projects.join(', '))}. It is not used for this project.</div>` : ''}</div>
  <div class="dd"><details class="sec2" data-det="${esc(c.key)}"${S.det.has(c.key) ? ' open' : ''}><summary>Details</summary><dl class="kv"><dt>Serial</dt><dd>${esc(c.serial || 'not readable')}</dd><dt>Volume UUID</dt><dd>${esc(c.uuid || '')}</dd>${(c.used_by || []).map((u) => `<dt>${nmHtml(u.project)}</dt><dd>Copy ${esc(u.role)} · ${fb(u.bytes)} used</dd>`).join('')}</dl></details></div>
  <div class="foot">${btn.join('')}</div></article>`;
}
function otherCard(c) {
  /* calc-layout: plain words; "This is a camera card" is never offered on archive-named / marker drives (neverCard, layout.js; the server refuses it too) */
  const remembered = /not prepared/i.test(c.why || ''), never = c.never_card || neverCard(c);
  const why = remembered ? 'Backup drive, not set up yet.' : (c.why || '') + '.';
  const tgtOff = c.target_allowed === false;
  const acts = S.ro ? '' : `${never || remembered ? '' : `<button class="btn" data-a="markcard" data-mount="${esc(c.mount)}">This is a camera card</button>`}<button class="btn" data-a="prepare" data-mount="${esc(c.mount)}"${tgtOff ? ' disabled' : ''}>${remembered ? 'Set up' : 'Use as backup drive'}</button>`;
  return `<article class="dc dr" data-key="${esc(c.key)}" data-role="${esc(c.role || '')}"><div class="dm"><h3><button class="grip" data-grip aria-label="Drag to reorder"><i></i><i></i><i></i></button>${nmHtml(c.name)}<span class="dr-chips"><span class="chip">unknown drive</span></span></h3></div>
  <div class="ds"><div class="where">${esc(why)} ${fb(c.capacity)}. Nothing was done to it.</div>${tgtOff ? `<div class="dv-block" role="note" data-tgt-why>${esc(c.target_blocked_why || 'This is a system drive, so it can never be a backup drive.')}</div>` : ''}</div>
  <div class="foot">${acts}</div></article>`;
}
function resolveForm(c) {
  const cams = (S.proj && S.proj.cameras) || [];
  if (!cams.length) return `<div class="panel" data-form><b>Which camera is this card from?</b><div class="note info">This project has no camera yet. Add one here, then file the card under it.</div>
  <div class="row mp-row"><label class="f">Camera name<input id="rf-new" placeholder="${esc(window.DITModelPick ? DITModelPick.nextName(cams) : 'Cam A')}" size="10"></label><div class="f"><label for="rf-newm">Model (optional)</label><span class="mp" data-mp><input id="rf-newm" data-mp-input role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="rf-newm-list" autocomplete="off" spellcheck="false" placeholder="Search the list or type your own" size="26"><ul id="rf-newm-list" role="listbox" aria-label="Camera models" hidden></ul><span class="sr mp-say" aria-live="polite"></span></span></div><button class="btn pri" data-a="rfaddcam">Add camera</button><button class="btn" data-a="cancelform">Cancel</button></div></div>`;
  return `<div class="panel" data-form><b>Which camera is this card from?</b><div class="row"><label class="f">Camera<select id="rf-cam">${cams.map((x) => `<option value="${x.id}">${esc(x.label)} ${esc(x.model || '')}</option>`).join('')}</select></label>
  <label class="f">Card label<input id="rf-card" placeholder="B02" size="8"></label><label class="f">Operator<input id="rf-op" placeholder="optional" size="12"></label></div>
  <label class="chk"><input type="checkbox" id="rf-id"> also write a small ID file to this card (the only write that can ever reach a card)</label>
  <div class="row"><button class="btn pri" data-a="doresolve" data-id="${c.job_id}">File it</button><button class="btn" data-a="cancelform">Cancel</button></div>
  <div class="where">Filing renames the folders on both drives. Checksums stay; nothing is copied again.</div></div>`;
}
const render1 = (c, inPanel) => c.type === 'card' ? cardCard(c, inPanel) : c.type === 'drive' ? driveCard(c) : otherCard(c);
const sigOf = (c) => { const o = JSON.parse(JSON.stringify(c)); delete o.clearance; delete o.decode_chip; delete o.gap_chip; o.hasSafety = !!c.clearance; if (o.decode) o.decode = { pending: o.decode.pending > 0 }; if (o.progress) { delete o.progress.frac; delete o.progress.speed; delete o.progress.eta; delete o.progress.files_done; delete o.progress.current; delete o.progress.bytes_copied; } const cs = window.DITCardSetup && DITCardSetup.needs(c) ? DITCardSetup.sig(c) + slotHolders() : ''; return JSON.stringify(o) + (S.form ? S.form.key : '') + S.ro + (S.ejectAsk === c.key ? 'E' : '') + (c.type === 'drive' ? slotHolders() : '') + cs + (S.form && S.form.key === c.key ? ((S.proj && S.proj.cameras) || []).length : ''); };
const slotHolders = () => ((S.st && S.st.cards) || []).filter((x) => x.type === 'drive' && x.role).map((x) => x.role + x.drive_id).join(',') + ((S.st && S.st.project) ? 'p' + S.st.project.id : '');
function orderCards(cards) {
  try { const l = window.DITLayout && DITLayout.get('tiles'); if (Array.isArray(l) && l.length) S.order = l.slice(); } catch (e) {}
  const known = new Set(S.order);
  cards.forEach((c) => { if (!known.has(c.key)) S.order.push(c.key); });
  const idx = new Map(S.order.map((k, i) => [k, i]));
  return cards.slice().sort((a, b) => idx.get(a.key) - idx.get(b.key));
}
/* a screen-reader-only status line for the milestones of a card (done, needs attention), never for every progress tick (review a11y-phone-6) */
function announce(t) { let r = $('#announce'); if (!r) { r = document.createElement('div'); r.id = 'announce'; r.className = 'vh'; r.setAttribute('role', 'status'); r.setAttribute('aria-live', 'polite'); document.body.appendChild(r); } r.textContent = ''; setTimeout(() => { r.textContent = t; }, 50); }
const cstate = new Map();
function milestone(c) {
  const was = cstate.get(c.key); cstate.set(c.key, c.state); if (was === undefined || was === c.state) return;
  const nm = c.camera ? c.camera + (c.card_label ? ' ' + c.card_label : '') : c.name;
  if (c.state === 'done') announce(nm + ': verified on both drives, safe to eject.');
  else if (['failed', 'one_copy', 'attention', 'mhl_error', 'blocked'].includes(c.state)) announce(nm + ': needs attention. ' + (c.label || ''));
}
function patchCards(cards) {
  let grid = $('#grid'); if (!grid) return;
  cards.forEach(milestone);
  /* a card whose job has a panel (running, or finished a moment ago: live.js) is NOT a tile in this grid; its tile is the body of that one panel, in the panel's slot */
  const pj = window.__live && window.__live.panelJobs ? window.__live.panelJobs() : null, inP = (c) => !!(pj && c.type === 'card' && c.job_id && pj.has(c.job_id));
  const all = orderCards(cards), list = all.filter((c) => !inP(c)), keep = new Set(list.map((c) => c.key)); grid.classList.toggle('many', list.length >= 4);
  $$('.dc', grid).forEach((n) => { if (!keep.has(n.dataset.key)) n.remove(); });
  const place = (c, host, panel, i) => {
    let n = $(`.dc[data-key="${CSS.escape(c.key)}"]`, host); const sg = sigOf(c) + (panel ? 'P' : '');
    if (!n || S.sig.get(c.key) !== sg) {
      const t = document.createElement('div'); t.innerHTML = render1(c, panel).trim(); const nn = t.firstChild;
      if (n) {
        if (S.dragging) return;
        const fa = n.contains(document.activeElement) ? document.activeElement : null;      /* keep keyboard focus and cursor on the same control after the tile is rebuilt */
        const fk = fa ? (fa.id ? `#${CSS.escape(fa.id)}` : (fa.dataset && fa.dataset.a ? `[data-a="${fa.dataset.a}"]${fa.dataset.sec ? `[data-sec="${fa.dataset.sec}"]` : ''}` : fa.matches('summary') ? 'summary' : '')) : '';
        const selRange = fa && typeof fa.selectionStart === 'number' && /^(INPUT|TEXTAREA)$/.test(fa.tagName) ? [fa.selectionStart, fa.selectionEnd] : null;
        const kept = window.DITKeep ? DITKeep.snap(n) : null;                                   /* what he typed in this tile (camera name, model, card label, project name) survives its redraw */
        host.replaceChild(nn, n);
        if (kept && window.DITKeep) DITKeep.restore(nn, kept);
        if (fk) { const f2 = nn.querySelector(fk); if (f2) { f2.focus({ preventScroll: true }); if (selRange && typeof f2.setSelectionRange === 'function') { try { f2.setSelectionRange(selRange[0], selRange[1]); } catch (e) {} } } }
      } else host.appendChild(nn);
      n = nn; S.sig.set(c.key, sg);
    } else if (c.progress) {                                  // progress only: no re-render, no flicker
      const b = $('[data-prog]', n), tx = $('[data-ptxt]', n), p = c.progress;
      if (b) { b.style.width = Math.round(p.frac * 100) + '%'; if (b.parentNode) b.parentNode.setAttribute('aria-valuenow', Math.round(p.frac * 100)); }
      if (tx) tx.textContent = `${p.phase} · ${Math.round(p.frac * 100)}% · ${fb(p.speed)}/s${p.eta != null ? ' · about ' + eta(p.eta) : ''} · file ${p.files_done}/${p.files_total}`;
    }
    if (window.DITSafety && c.type === 'card') DITSafety.patchTile(n, c);                      /* the clearance row and the two chips change in place */
    if (!panel) { const at = grid.children[i]; if (at !== n && !S.dragging) grid.insertBefore(n, at || null); }
  };
  all.filter(inP).forEach((c) => { const slot = $(`.lv[data-job="${c.job_id}"] [data-slot]`); if (slot) place(c, slot, true, 0); });
  list.forEach((c, i) => place(c, grid, false, i));
  if (window.DITSafety) DITSafety.dayChip();
  if (!all.length && !$('#empty')) grid.insertAdjacentHTML('beforebegin', '<div class="panel" id="empty">Plug in a camera card or a backup drive. That is all it takes.</div>');
  if (all.length && $('#empty')) $('#empty').remove();
}
window.DITCards = { repatch: () => { if (S.st && $('#grid')) patchCards(S.st.cards); } };      /* live.js asks for it whenever a panel is created, finished or removed (the card tile moves between the grid and the panel) */


/* ---------- views ---------- */
async function viewOffload() {
  const m = $('#main'); if (!S.st) await poll(); const st = S.st;
  if (!st || !Array.isArray(st.cards)) throw new TypeError('state missing');       /* the server did not answer: the page shows the calm "could not load" line, never a script error */
  m.innerHTML = `<div class="pgh"><h1 style="margin:0;font-size:var(--t4)">Offload</h1><span class="chip sf-day" id="sf-day" title="Cards of this shooting day that are verified and signed off as cleared to format in the camera"></span><span class="pulse" id="pulse" role="status"><i></i><span id="pulse-t">Live</span></span></div><div id="livemain"></div><div id="newcard"></div><div id="banner"></div>
    <h2 class="sec" id="cards-h">Cards and drives</h2><div class="grid" id="grid"></div><h2 class="sec">Earlier offloads</h2><div class="muted small hid-line" id="hid-line" style="visibility:hidden"><span id="hid-t">&nbsp;</span> <button type="button" class="btn link" id="hid-b" data-a="hidtoggle" aria-controls="hid-rows" aria-expanded="false" tabindex="-1">Show</button></div><div id="hid-rows"></div><div id="recent"></div>`;
  $('#hid-b').onclick = hidToggle;
  S.sig.clear(); patchCards(st && st.cards ? st.cards : []); recent(st || {}); banner(st || {}); if (S.showHidden) hidRows();
  if (window.__dvReserve) window.__dvReserve();                                  /* room for the drives that wait for a role, before they arrive (no layout shift) */
  if (window.__live) window.__live.mount();
}
function recent(st) {
  const r = $('#recent'); if (!r) return;
  hidLine(st);
  const sf = S.form && S.form.standalone ? resolveForm({ job_id: S.form.job }) : '';
  const skip = window.__live ? window.__live.shownIds() : [];
  const rows = st.recent_jobs.filter((c) => !skip.includes(c.job_id));
  const sg = JSON.stringify(rows) + sf + S.ro; if (r.dataset.sig === sg) return; r.dataset.sig = sg;
  r.innerHTML = sf + (rows.length ? `<table class="off">${OFF_HEAD}${rows.map((c) => offRow(c)).join('')}</table>` : '<div class="muted">No other offloads yet.</div>');
}
/* the small "Deleted project" chip: one fixed size, plain, on every unfinished or failed row of a deleted project (Offload, alerts, dailies, clearance) */
const delChip = (r) => (r && r.project_deleted ? '<span class="chip del-chip" data-del-chip title="This project was deleted. Restore it in Setup to bring its offloads back.">Deleted project</span>' : '');
window.delChip = delChip;
const OFF_HEAD = '<tr><th>Camera</th><th>Card</th><th>Roll</th><th>Files</th><th>Size</th><th>State</th><th>Clearance</th><th></th></tr>';
/* one row of the offload tables (Earlier offloads, and the read-only hidden ones) */
function offRow(c, hidden) {
  const ro = hidden ? '' : (c.can_resolve && !S.ro ? `<button class="btn" data-a="resolve" data-id="${c.job_id}">Choose camera</button>` : '');
  return `<tr data-offrow="${c.job_id}"${hidden ? ' data-hidden-row' : ''}><td>${esc(c.camera || 'UNRESOLVED')}</td><td>${esc(c.card_label || c.source_name)}${window.DITFolders ? DITFolders.cardCell(c) : ''}</td><td>${esc(c.roll || '')}</td><td>${c.files}</td><td>${fb(c.bytes)}</td><td>${esc(c.label)}${c.duplicate ? `<br><span class="muted small" data-duplicate>${esc(c.duplicate.text)}</span>${c.duplicate.can_discard && !hidden && !S.ro ? ` <button class="btn bad" data-a="discarddup" data-id="${c.job_id}">Remove this ${c.duplicate.unfinished ? 'unfinished ' : ''}duplicate</button>` : ''}` : ''}${c.partial_of ? `<br><span class="muted small">${esc(c.partial_of.text)}</span>` : ''}${c.identity === 'unresolved' && !hidden ? ' · identity needs you' : ''}${hidden ? `<span class="chip del-chip" data-del-chip title="${esc(c.project_name ? 'Project ' + c.project_name + (c.deleted_at ? ', deleted ' + deletedWhen(c.deleted_at) : '') : 'Deleted project')}">Deleted project</span>` : delChip(c)}</td><td>${esc(c.clearance ? c.clearance.text : '')}</td><td>${ro}${c.clearance && c.clearance.state !== 'not_ready' ? `<button class="btn" data-a="clearance" data-id="${c.job_id}">Clearance</button>` : ''}<button class="btn" data-a="jobreport" data-id="${c.job_id}">Report</button></td></tr>`;
}
/* "2026-11-08T10:00:00.000Z" -> "8 Nov 2026, 10:00" in local time; an unreadable value is shown as it came */
function deletedWhen(iso) { const t = Date.parse(iso); return t ? new Date(t).toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : String(iso || ''); }
/* "N offloads from deleted projects are hidden" + Show/Hide. One 20px line, painted on every poll, never added or removed: only its text (and visibility) change. */
function hidLine(st) {
  const el = $('#hid-line'); if (!el) return;
  const n = (st && st.hidden_offloads && st.hidden_offloads.count) || 0, t = $('#hid-t'), b = $('#hid-b');
  const txt = n ? (n === 1 ? '1 offload from a deleted project is hidden' : n + ' offloads from deleted projects are hidden') : ' ';
  if (t.textContent !== txt) t.textContent = txt;
  const vis = n || S.showHidden ? 'visible' : 'hidden'; if (el.style.visibility !== vis) el.style.visibility = vis;
  const w = S.showHidden ? 'Hide' : 'Show'; if (b.textContent !== w) b.textContent = w;
  b.setAttribute('aria-expanded', S.showHidden ? 'true' : 'false'); b.tabIndex = n || S.showHidden ? 0 : -1;
  if (S.showHidden && S.hiddenJobs && !S.hidBusy && n !== S.hiddenJobs.length) { S.hidBusy = true; hidRows().finally(() => { S.hidBusy = false; }); }   /* an open reveal follows the count; it is never collapsed */
}
async function hidRows() {
  const host = $('#hid-rows'); if (!host) return;
  if (!S.showHidden) { host.innerHTML = ''; host.dataset.sig = ''; return; }
  try { S.hiddenJobs = (await api('/hidden_offloads')).jobs || []; } catch (e) { toast('Could not load the hidden offloads: ' + e.message, 5000); S.showHidden = false; hidLine(S.st); return; }
  if (!S.showHidden) return;
  host.innerHTML = S.hiddenJobs.length ? `<table class="off hid-tab">${OFF_HEAD}${S.hiddenJobs.map((c) => offRow(c, true)).join('')}</table>` : '<div class="muted small">Nothing is hidden.</div>';
}
function hidToggle() { S.showHidden = !S.showHidden; hidLine(S.st); hidRows(); }
function banner(st) {
  const b = $('#banner'); if (!b) return;
  /* the same warning twice is one row with a count (review ux-shoot-day-07) */
  const g = new Map();
  st.alerts.filter((a) => a.level === 'bad' || a.level === 'warn').forEach((a) => { const k = (a.card_key || a.kind) + '|' + a.text; if (g.has(k)) { const e = g.get(k); e.ids.push(a.id); } else g.set(k, { a, ids: [a.id] }); });
  const w = [...g.values()].slice(0, 3);
  const sig = JSON.stringify(w.map((e) => e.ids)) + S.ro; if (b.dataset.sig === sig) return; b.dataset.sig = sig;
  b.innerHTML = w.map(({ a, ids }) => `<div class="note ${a.level === 'bad' ? 'bad' : ''}" style="margin-bottom:8px"><b>${esc(a.card_key || a.kind)}</b> ${esc(a.text)}${ids.length > 1 ? ` <span class="chip">x${ids.length}</span>` : ''} ${S.ro ? '' : `<button class="btn ghost" data-a="dismiss" data-id="${ids.join(',')}">Dismiss</button>`}</div>`).join('') + (g.size > w.length ? `<div class="muted small" style="margin-bottom:8px">and ${g.size - w.length} more in Settings, Alerts</div>` : '');
}
/* "2026-11-08T18:19:14" -> "8 Nov, 18:19" (local time; the raw text stays in the tooltip) */
function madeAt(iso) { const t = Date.parse(iso); return t ? new Date(t).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }) : String(iso || ''); }
/* MADE REPORTS grouped by day, then by offload: the day's own reports at the day level; every offload has a header
   (camera + card, start-end, Copy A / B drives, files and size) that jumps to Offload > Earlier offloads, with its card report, clip list and thumbnail sheet under it. A revision is "Rev 2" with the older
   ones in an expandable row. */
const REP_KIND = { card: 'Card report', thumbs: 'Thumbnail sheet', clips: 'Clip list', day: 'Day report', project: 'Project report', clip: 'Clip report', volume: 'Drive report', contact: 'Contact sheet' };
const hhmm = (s) => { const m = /[T ](\d{2}:\d{2})/.exec(String(s || '')); return m ? m[1] : ''; };
function repGroups(j) {
  const jobs = j.jobs || {}, days = j.days || {}, by = {};
  j.reports.forEach((r) => { const k = r.level + ' · ' + r.ref; (by[k] = by[k] || []).push(r); });
  const items = Object.entries(by).map(([k, rs]) => { const rev = Math.max(...rs.map((r) => r.rev)); const cur = rs.filter((r) => r.rev === rev); const olds = [...new Set(rs.filter((r) => r.rev < rev).map((r) => r.rev))].sort((a, b) => b - a);
    return { k, rs, rev, cur, lr: cur[0], olds }; });
  const G = {}, other = [];
  items.forEach((it) => {
    const jb = it.lr.job_id ? jobs[it.lr.job_id] : null, did = it.lr.day_id || (jb && jb.day_id);
    if (!did || !days[did]) { other.push(it); return; }
    const g = (G[did] = G[did] || { day: days[did], items: [], jobs: {} });
    if (it.lr.job_id) (g.jobs[it.lr.job_id] = g.jobs[it.lr.job_id] || []).push(it); else g.items.push(it);
  });
  return { G, other, jobs };
}
function repRow(it) {
  const lay = /\(([^)]+) layout\)/.exec(it.lr.title || ''), nm = (REP_KIND[it.lr.level] || it.lr.title || it.k) + (lay ? ' (' + lay[1] + ')' : '');
  const full = it.lr.title || nm;
  const rv = `<span class="rv-n">Rev ${it.rev}</span>${it.olds.length ? ` <button type="button" class="rv-t" data-a="revtoggle" data-k="${esc(it.k)}" aria-expanded="false" title="Show the earlier revisions (they are kept)">${it.olds.length} earlier</button>` : ''}`;
  const old = it.olds.map((n) => `<tr class="rv-old" data-rvk="${esc(it.k)}" hidden><td class="mut">${esc(nm)}</td><td>Rev ${n}</td><td>${DITLinks.buttons(it.rs.filter((r) => r.rev === n), full + ' r' + n)}</td><td class="mt" title="${esc(it.rs.find((r) => r.rev === n).created)}">${esc(madeAt(it.rs.find((r) => r.rev === n).created))}</td><td></td></tr>`).join('');
  return `<tr class="rg-r"><td class="rg-t"><b>${esc(nm)}</b></td><td class="rg-v">${rv}</td><td>${DITLinks.buttons(it.cur, full + ' r' + it.rev) /* REPORT-LINKS */}</td><td class="mt" title="${esc(it.cur[0].created)}">${esc(madeAt(it.cur[0].created))}</td><td>${delBtn('report', it.lr.id, full + ' r' + it.rev)}</td></tr>${old}`;
}
function repJobHead(jb) {
  const who = [jb.camera, jb.card].filter(Boolean).join(' · ');
  const t = hhmm(jb.started) && hhmm(jb.finished) ? hhmm(jb.started) + '–' + hhmm(jb.finished) : hhmm(jb.started);
  const cp = (jb.copies || []).map((c) => `<span class="nb">Copy ${esc(c.role)} ${esc(c.drive || '')}</span>`).join(' ');
  return `<tr class="rg-h" data-a="gotojob" data-id="${jb.id}"><td colspan="5"><button type="button" class="rg-n" data-a="gotojob" data-id="${jb.id}" title="Show this offload in Offload, Earlier offloads">${esc(who || 'Offload')}</button>
    <span class="rg-m">${t ? `<span class="nb">${esc(t)}</span>` : ''}${cp}<span class="nb">${jb.files} files · ${esc(fb(jb.bytes))}</span></span></td></tr>`;
}
async function viewReports() {
  const j = await api('/reports');
  const { G, other, jobs } = repGroups(j);
  const proj = S.st.project, day = S.st.day;
  const dayIds = Object.keys(G).sort((a, b) => (G[b].day.date + String(G[b].day.n).padStart(4, '0')).localeCompare(G[a].day.date + String(G[a].day.n).padStart(4, '0')));
  let rows = '';
  dayIds.forEach((id) => {
    const g = G[id], d = g.day;
    rows += `<tr class="rg-day"><td colspan="5">D${String(d.n).padStart(2, '0')} · ${esc(d.date)}</td></tr>${g.items.map(repRow).join('')}`;
    Object.keys(g.jobs).sort((a, b) => String(jobs[a].started || '').localeCompare(String(jobs[b].started || ''))).forEach((jid) => { rows += repJobHead(jobs[jid]) + g.jobs[jid].map(repRow).join(''); });
  });
  if (other.length) rows += `<tr class="rg-day"><td colspan="5">Project and other</td></tr>${other.map(repRow).join('')}`;
  $('#main').innerHTML = `<div class="row" style="margin-top:0">${S.ro ? '' : '<button class="btn pri big" id="mk-open" data-a="makereport">Make report</button><button class="btn big" id="nle-open" data-a="nle" title="Video + synced sound to Final Cut, Premiere, Resolve, Avid or an EDL">Export to NLE</button>'}${S.ro ? '' : `${day ? `<button class="btn big" data-a="closeday" data-id="${day.id}" title="Report, handover folder and summary for the day">Close day</button><button class="btn big" data-a="reverifyday" data-id="${day.id}" title="Read every verified file again and compare it with the MHL">Re-check day</button>` : ''}`}</div>
  <div id="mkres" class="mklist"></div><div class="muted" id="rvres" role="status"></div>
  <h2 class="sec">Made reports</h2>${rows ? `<div class="tw"><table class="rtab"><thead><tr><th>Report</th><th>Revision</th><th>Open</th><th>Made</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>` : `<div class="panel list-empty">No reports yet. Press <b>Make report</b>, or offload a card: the first one builds a report by itself.</div>`}${await deletedList('reports')}`;
}


async function viewSetup() {
  /* Settings > Setup keeps only what is app-wide: this Mac, the gear list, the built-in camera models, guard rails. Everything about one project lives in the Project tab. */
  const gear = await api('/gear'); const cat = await api('/camera-catalogue');
  S.proj = S.st.project ? await api('/project/' + S.st.project.id) : null;
  const disabled = S.ro ? 'disabled' : '';
  $("#main").innerHTML = `${window.DITReady ? DITReady.panel() : ""}<div class="muted small" id="pj-moved" style="grid-column:1/-1">Project settings moved to the <button type="button" class="linkbtn" data-go="project">Project tab</button>.</div>
  ${gear.assets_url ? `<h2 class="sec">Gear</h2><div class="panel"><div class="row"><button class="btn" data-a="gearrefresh" ${disabled}>Refresh gear list</button><span class="muted">${gear.gear.length} items saved · last refresh ${esc(gear.last_refresh ? localTs(gear.last_refresh) : 'never')} ·${gear.pending} added on set, waiting to be sent to the gear list</span></div></div>` : ''}
  <h2 class="sec">Camera models (built in)</h2><details class="panel sec2"><summary>Show the ${cat.models.length} models we know</summary><table><tr><th>Model</th><th>Gear items (serial)</th><th>Card slots</th><th>File systems</th><th>HFS+</th><th>Split / spanned clips</th><th>Rule</th><th>Evidence</th></tr>${cat.models.map((m) => `<tr><td>${esc(m.brand)} ${esc(m.model)}</td><td>${m.units.length ? m.units.map((o) => esc(o.code || o.uid) + ' · ' + (o.serial ? esc(o.serial) : '<span class="muted">no serial in the gear list</span>')).join('<br>') : ''}</td><td>${esc(m.slots)}</td><td>${esc(m.fs)}</td><td>${m.hfs ? 'yes' : 'no'}</td><td>${esc(m.split)}</td><td>${esc(m.rule)}</td><td class="evs">${evChips(m.ev)}</td></tr>`).join('')}</table><div class="muted small">Evidence words: official doc, sample file, unverified. No real camera sample has been opened yet.</div></details>`;
}

/* Settings is a rail tab with five pages (Setup, Alerts, Group, Agents, System); Sync is a rail tab with two (Lanes, Match). "settings" / "sync" alone open the page this viewer used last. */
const SUBS = { settings: ['setup', 'alerts', 'group', 'agents', 'system'], sync: ['lanes', 'match'] };
const SUBLABEL = { setup: 'Setup', alerts: 'Alerts', group: 'Group', agents: 'Agents', system: 'System', lanes: 'Lanes', match: 'Match' };
const subTab = (v) => (TABOF[v] === 'settings' && SUBS.settings.includes(v)) ? 'settings' : (TABOF[v] === 'sync' && SUBS.sync.includes(v)) ? 'sync' : '';
function subLast(tab) { let p = ''; try { p = localStorage.getItem('dit-sub-' + tab) || ''; } catch (e) {} return SUBS[tab].includes(p) ? p : SUBS[tab][0]; }
async function viewAlerts() {
  const a = await api('/alerts'); const act1 = a.alerts.filter((x) => x.active), old = a.alerts.filter((x) => !x.active);
  const vir = (window.DITAlerts && DITAlerts.virtual) ? DITAlerts.virtual() : [];                /* the link alert ("The other Mac is away") is raised here, not by the server */
  const row = (x, live) => `<tr><td>${esc(x.created)}</td><td>${esc(x.card_key || '')}</td><td>${esc(x.text)}</td><td>${live && !S.ro ? `<button class="btn" data-a="dismissa" data-id="${x.id}">Dismiss</button>` : ''}</td></tr>`;
  const vrow = (x) => `<tr data-virtual="${esc(x.kind)}"><td>${esc(x.created ? madeAt(x.created) : "now")}</td><td>${esc(x.card_key || "Link")}</td><td>${esc(x.text)}</td><td><button class="btn" data-a="linkdetails">Details</button></td></tr>`;
  const tgMode = a.telegram.mode;                                                              /* an older server does not send it: no switch */
  const tgBox = tgMode === undefined ? '' : `<fieldset class="dv-fs" id="tg-mode-box"><legend>Telegram</legend>
    <label class="chk"><input type="radio" name="tg-mode" value="important" ${tgMode !== 'everything' ? 'checked' : ''} ${S.ro ? 'disabled' : ''}> Finished offloads and big failures only (default)</label>
    <label class="chk"><input type="radio" name="tg-mode" value="everything" ${tgMode === 'everything' ? 'checked' : ''} ${S.ro ? 'disabled' : ''}> Everything</label>
    <div class="muted small">Sent: one message when an offload is finished and safe to eject, and one when something goes wrong with data at risk (a copy or verify failed, a checksum or MHL mismatch, the card stopped reading). A drive not connected, one copy only, identity notes and everything else stay in this list.</div></fieldset>`;
  $('#main').innerHTML = `${tgBox}<div class="muted small" style="margin-bottom:8px">${a.telegram.configured ?`Telegram: on · ${a.telegram.queued} queued · last sent ${esc(a.telegram.last_ok || 'never')}${a.telegram.last_error ? ' · last error ' + esc(a.telegram.last_error) : ''}` : 'Alerts also appear in macOS Notification Center. Telegram is optional and not set up.'}</div>
  ${act1.length || vir.length ? `<table><tr><th>When</th><th>Card</th><th>Alert</th><th></th></tr>${vir.map(vrow).join('')}${act1.map((x) => row(x, true)).join('')}</table>` : '<div class="panel list-empty">Nothing needs attention.</div>'}
  ${old.length ? `<details class="panel sec2" style="margin-top:12px"><summary>Earlier alerts (${old.length})</summary><table><tr><th>When</th><th>Card</th><th>Alert</th><th></th></tr>${old.map((x) => row(x, false)).join('')}</table></details>` : ''}`;
}
async function viewSystem() {
  const [h, r, au] = await Promise.all([api('/health'), api('/camera-rules'), api('/audit?n=60')]); const s = S.st.settings;
  const tog = (k, l) => `<label class="chk"><input type="checkbox" data-set="${k}" ${s[k] ? 'checked' : ''} ${S.ro ? 'disabled' : ''}> ${l}</label>`;
  const tg = S.st.telegram, fr = S.st.internal.free;
  $('#main').innerHTML = `<div class="panel"><div class="row" style="margin-top:0"><span class="chip ok" id="ver">v${esc(h.version)}</span><span class="chip ${h.watcher ? 'ok' : 'bad'}">watcher ${h.watcher ? 'on' : 'OFF'}</span><span class="chip ${h.ascmhl ? 'ok' : 'bad'}">ascmhl ${h.ascmhl ? 'available' : 'missing'}</span><span class="chip">${h.volumes} volumes seen</span><span class="chip">${S.st.keep_awake ? 'holding the Mac awake' : 'idle'}</span>
    <span class="chip ${fr < 15e9 ? 'warn' : ''}" id="free">internal ${fb(fr)} free</span><span class="chip ${!tg.configured || !tg.queued ? 'ok' : 'warn'}" id="tg">${tg.configured ? 'Telegram on' + (tg.queued ? ' · ' + tg.queued + ' queued' : '') : 'Alerts on this Mac'}</span></div>
  <div class="row" style="flex-direction:column;align-items:flex-start;gap:10px">${tog('source_verify', 'Re-read the card at the end and compare (source verification)')}${tog('mhl_official_check', 'Check each ASC MHL history with the official ascmhl tool')}${tog('ro_remount', 'Remount cards read-only when detected')}${tog('auto_open_day', "Open today's shooting day by itself with the first card")}${tog('keep_awake', 'Keep the Mac awake while a job runs')}${tog('sync_sound', 'Sync sound: match sound files to video clips by themselves (timecode, slate, waveform)')}${tog('remote_actions', 'Allow paired phones to act (Remote actions; off = phones only watch). Pairing is in Setup, Phone')}${'nudge_on' in s ? tog('nudge_on', 'Show occasional website and support message') : ''}</div>
  <div class="muted small">Closed lid or sleep: nothing is lost. On wake the server looks at what is plugged in; interrupted jobs resume by themselves, files already written are checked, unfinished ones redone.</div></div>
  <details class="panel sec2"><summary>Audit log: ${au.chain.ok ? 'chain intact · ' + au.chain.lines + ' lines' : '<b>chain BROKEN at line ' + au.chain.broken_at + '</b>'}</summary><table><tr><th>When</th><th>Action</th><th>Detail</th></tr>${au.tail.slice().reverse().map((x) => `<tr><td>${esc(x.t)}</td><td>${esc(x.a)}</td><td class="mono">${esc(JSON.stringify(Object.fromEntries(Object.entries(x).filter(([k]) => !['t', 'a', 'prev', 'h'].includes(k)))))}</td></tr>`).join('')}</table></details>
  <details class="panel sec2"><summary>How a card is matched to a camera (per format)</summary><table><tr><th>Format</th><th>What it looks for</th><th>Yields</th><th>File systems (HFS+?)</th><th>Evidence per claim</th></tr>${r.rules.map((x) => `<tr><td>${esc(x.name)}</td><td>${esc(x.records)}</td><td>${esc(x.yields)}</td><td>${esc(x.fs)}</td><td>${esc(x.verified)}</td></tr>`).join('')}</table></details>`;
}
const debounce = (f, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => f(...a), ms); }; };
/* The rail (9 tabs): Offload, Project, Clips, Dailies, Sync, Drives, Reports, Calculator, Settings. TABOF maps every page to the tab that stays lit. Other scripts register their page in VIEWS. */
const VIEWS = { offload: viewOffload, reports: viewReports, setup: viewSetup, alerts: viewAlerts, system: viewSystem };
const TABOF = { offload: 'offload', live: 'offload', project: 'project', library: 'library', dailies: 'dailies', sync: 'sync', lanes: 'sync', match: 'sync', drives: 'drives', disks: 'drives', reports: 'reports', calc: 'calc', settings: 'settings', more: 'settings', setup: 'settings', alerts: 'settings', group: 'settings', agents: 'settings', system: 'settings', ready: 'settings' };
function pageHead(v) {
  const h = $('#phead'), t = subTab(v);
  if (t) h.innerHTML = `<div class="pgh" style="margin:0"><div class="subnav" role="group" aria-label="${t === 'settings' ? 'Settings pages' : 'Sync pages'}">${SUBS[t].map((p) => `<button type="button" data-go="${p}" ${v === p ? 'aria-current="page"' : ''}>${SUBLABEL[p]}</button>`).join('')}</div></div>`;
  else h.innerHTML = '';
}
let navId = 0;
/* "app should remember ... which screen": the page he is on is also kept per Mac AND per macOS user in the layout store (setting ui_layout[user].view), next to the browser's own
   'dit-view'. The native window starts with a fresh browser store more often than a tab does, and this one survives that. 'ready' (first-run help) is never the remembered page. */
function rememberView(v) {
  try {
    if (v === 'ready' || !S.st || !window.DITLayout) return;
    clearTimeout(rememberView.t);
    rememberView.t = setTimeout(() => { try { if (DITLayout.get('view') !== S.view && S.view !== 'ready') DITLayout.set('view', S.view); } catch (e) {} }, 400);       /* a quick run of tab clicks writes once */
  } catch (e) {}
}
/* the page to open first: this browser's own memory wins; with none (a fresh window store) the one kept for this user on this Mac; only a page that exists */
function lastView() {
  let own = ''; try { own = localStorage.getItem('dit-view') || ''; } catch (e) {}
  let kept = ''; try { kept = (window.DITLayout && DITLayout.get('view')) || ''; } catch (e) {}
  const v = own || kept;
  return v && v !== 'ready' && (VIEWS[v] || SUBS[v]) ? v : S.view;
}
async function show(v) {
  if (v === 'more') v = 'settings';
  if (SUBS[v]) v = subLast(v);                                                                  /* "settings" / "sync" = the page this viewer used last */
  if (!VIEWS[v]) v = 'offload';
  { const t = subTab(v); if (t) { try { localStorage.setItem('dit-sub-' + t, v); } catch (e) {} } }
  const my = ++navId; S.view = v; save(); closeStatus(); rememberView(v);
  $$('.tab').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.v === TABOF[v]))); pageHead(v);
  document.body.dataset.view = v; document.body.dataset.tab = TABOF[v] || ''; document.dispatchEvent(new CustomEvent('dit-view', { detail: { view: v, tab: TABOF[v] } }));      /* shell.js: phone More button, collapsible groups; CSS hooks */
  const m = $('#main'); let done = false, drawn = false;
  /* the placeholder is only for a page that has drawn NOTHING yet: a page that painted at once (remembered data, instant.js) and is still waiting for a slow trailing panel keeps what it painted */
  const seen = new MutationObserver(() => { drawn = true; }); seen.observe(m, { childList: true });
  const sk = setTimeout(() => { seen.disconnect(); if (!done && my === navId && !drawn) m.innerHTML = '<span class="skel"></span><span class="skel"></span><span class="skel"></span>'; }, 300);       /* nothing that takes under 300 ms shows a placeholder */
  const pj0 = String(S.st && S.st.project ? S.st.project.id : ''), again = m.dataset.pv === v && m.dataset.pj === pj0 && window.DITKeep ? DITKeep.snap(m) : null;      /* never carried to another project */                  /* the same page drawn again (a revalidation, a second tab click): what he typed comes back */
  try { await VIEWS[v](); if (again && my === navId) DITKeep.restore(m, again); m.dataset.pv = v; m.dataset.pj = pj0; }
  catch (e) {
    /* a script error ("null is not an object (evaluating 'st.cards')") is never shown to him: one calm sentence per page, Retry on its own line (DIT-ST-01) */
    const jsErr = e instanceof TypeError || e instanceof ReferenceError || e instanceof SyntaxError || e instanceof RangeError;
    const nm = { offload: 'offload', reports: 'reports', setup: 'setup', alerts: 'alerts', system: 'system' }[v] || (($(`.tab[data-v="${v}"] .tl`) || {}).textContent || 'this').toLowerCase();
    if (my === navId) m.innerHTML = `<div class="note bad"><b>The ${esc(nm)} page could not load.</b> <span class="muted">${jsErr ? 'The DIT server did not answer.' : esc(e.message)}</span><div class="err-act"><button class="btn" data-a="retryview">Try again</button></div></div>`;
  }
  finally { done = true; clearTimeout(sk); seen.disconnect(); }
  stackify();
}

/* every table becomes stacked cards on a phone: the header cells are copied onto the data cells as labels */
function stackify() {
  $$('#main table').forEach((t) => {
    if (t.dataset.rt) return; const rows = [...t.rows]; if (!rows.length) return;
    const head = rows[0].cells.length && [...rows[0].cells].every((c) => c.tagName === 'TH') ? rows[0] : null;
    t.dataset.rt = '1'; if (!head) return; const labels = [...head.cells].map((c) => c.textContent.trim());
    head.classList.add('hd'); t.classList.add('rt');
    rows.slice(1).forEach((r) => { [...r.cells].forEach((c, i) => { if (c.colSpan > 1) { c.dataset.l = ''; return; } c.dataset.l = labels[i] || ''; }); });
  });
}
new MutationObserver(debounce(stackify, 60)).observe($('#main') || document.body, { childList: true, subtree: true });      /* only the page body holds tables (stackify reads #main): a toast, a drawer or the header no longer wakes it */

/* ---------- connection and header ---------- */
function renderConn() {
  const c = $('#conn');
  if (window.KitConn) { c.hidden = true; if (S.down) KitConn.fail(); else KitConn.ok(); return; }       /* ONE connection strip (kit conn.js): live, reconnecting, offline with the age; the data under it dims */
  if (!S.down) { c.hidden = true; return; }
  const s = S.okAt ? Math.max(0, Math.round((Date.now() - S.okAt) / 1000)) : null;
  c.hidden = false; c.innerHTML = `<span class="ctext"><b>Lost connection.</b>${s == null ? '' : ' Last update ' + (s < 5 ? 'just now' : s + ' s ago') + '.'} Retrying.</span>`;
  if (window.__banner) window.__banner();
}
function setDown(d) { if (S.down === d) return; S.down = d; document.body.classList.toggle('offline', d); renderConn(); }
setInterval(() => { if (S.down) renderConn(); }, 1000);
function openStatus(o) { const p = $('#stp'), b = $('#stat'); p.hidden = !o; if (b.tagName === 'BUTTON') b.setAttribute('aria-expanded', String(!!o)); }
function closeStatus() { openStatus(false); }
/* theme: Dark / Light / Blue / System is the shared ui-kit theme.js (the header menu, loaded in <head> so the theme is set before first paint). DITTheme = old name, kept for the test scripts. */
window.DITTheme = window.KitTheme;

/* ---------- polling ---------- */
let stateTag = '';
/* INSTANT: a state that arrived WITHOUT a fetch (the answer of an action, a server push, an optimistic paint) goes through the same poll() pipeline as a fetched one, so every hook
   that wraps poll() (alerts, banner) sees it. kind: 'post' | 'sse' (server truth, dropped when older than what is shown) | 'opt' | 'revert' (the page's own guess / undo of it). */
async function pushState(st, kind, tag) {
  if (kind === 'sse' && S.optPending > 0) { S.sseHold = st; return; }                           /* a guess is on screen: the push waits until the action's own answer is in */
  if ((kind === 'post' || kind === 'sse') && st && st.seq != null) { if (st.seq < (S.seq || 0)) return; }
  if (kind === 'post') S.freshAt = performance.now();
  if ((kind === 'post' || kind === 'sse') && tag) stateTag = tag;                           /* the next conditional poll says "I hold this one" and gets a 304 */
  S.pushed = st;
  return poll();
}
async function fetchState() {
  if (S.pushed) { const st = S.pushed; S.pushed = null; if (st.seq != null && st.seq > (S.seq || 0)) S.seq = st.seq; return st; }
  /* an unchanged screen answers 304 with no body: nothing is downloaded, parsed or painted (review speed-7) */
  const r = await fetch('/api/state', stateTag && S.st ? { headers: { 'If-None-Match': stateTag } } : {});
  if (r.status === 304 && S.st) return null;
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  stateTag = r.headers.get('ETag') || '';
  if (j.seq != null) { if (j.seq < (S.seq || 0)) return null; S.seq = j.seq; }              /* a late answer older than a pushed one is dropped */
  if (S.optPending > 0) { S.sseHold = j; return null; }                                     /* a guess is on screen: this answer (asked before it) waits until the action has its own */
  return j;
}
/* INSTANT: poll() is shared. Callers that wait on it right after an action (`await api(...); await poll()`) get an immediate answer when that action's own answer already carried the fresh
   state (S.freshAt, 250 ms); overlapping calls share one request; a pushed state waits for the request in flight and is applied after it, never dropped. */
let pollP = null;
function poll() {
  if (!S.pushed && S.freshAt && performance.now() - S.freshAt < 250) return Promise.resolve();
  if (S.pushed) return doPoll();                                                              /* a state that is already here is applied NOW, never queued behind a request in flight */
  if (pollP) return pollP;
  pollP = doPoll().finally(() => { pollP = null; });
  return pollP;
}
async function doPoll() {
  try {
    const st = await fetchState();
    if (st === null) { S.okAt = Date.now(); setDown(false); return; }
    S.st = st; S.ro = !!st.read_only; S.okAt = Date.now(); setDown(false); $('#rob').hidden = !S.ro;
    const dn = st.day ? `D${String(st.day.n).padStart(2, '0')}` : '';
    { const p = $('#proj'), nm = st.project ? st.project.name : '', m = /^(\d{4}-\d{2}-)(.+)$/.exec(nm);   /* a phone hides the year-month prefix (every name starts with it) and keeps the client part */
      const lbl = !st.project ? 'No project' : (m ? '<span class="pj-d">' + esc(m[1]) + '</span>' + esc(m[2]) : esc(nm)) + (dn ? ' · ' + esc(dn) : '');
      p.innerHTML = `<span class="pj-go" data-pj-go>${lbl}</span><span class="pj-caret" data-pj-caret aria-hidden="true"></span>`;
      p.title = st.project ? nm + (dn ? ' · ' + dn : '') + '. Click name for Project tab, arrow to switch.' : 'No project. Click for Project tab, arrow to switch.'; }
    if (window.DITHdrSum) DITHdrSum.update(st);
    $('#proj').className = 'chip ' + (st.project ? '' : 'warn'); $('#dayc').textContent = st.day ? `${dn} · ${st.day.date}` : 'no shooting day yet';
    const set = (id, t, c) => { const e = $(id); if (e) { e.textContent = t; if (c != null) e.className = 'chip ' + c; } };
    set('#ver', 'v' + st.version); set('#tg', st.telegram.configured ? `Telegram on${st.telegram.queued ? ' · ' + st.telegram.queued + ' queued' : ''}` : 'Alerts on this Mac', !st.telegram.configured || !st.telegram.queued ? 'ok' : 'warn');
    set('#free', `internal ${fb(st.internal.free)} free`, st.internal.free < 15e9 ? 'warn' : '');
    if (S.view === 'offload') { if (!$('#grid')) await viewOffload(); else { patchCards(st.cards); recent(st); banner(st); if (window.__live) window.__live.repaint(); } }      /* the panels show their card (name, tile): a card list that changed redraws them */
  } catch (e) { setDown(true); }
}
/* a hidden tab barely polls; coming back polls at once. While the server's push stream is alive (instant.js sets S.sseAt on every frame and ping) polling is only a 30 s safety net. */
let timer; const loop = () => { poll(); timer = setTimeout(loop, document.hidden ? 30000 : (S.sseAt && Date.now() - S.sseAt < 25000) ? 30000 : 1500); };
document.addEventListener('visibilitychange', () => { if (!document.hidden && timer) { clearTimeout(timer); loop(); } });

/* ---------- drag to reorder (grip, 4 px threshold; Up/Down keys) ---------- */
function initDrag() {
  document.addEventListener('pointerdown', (e) => {
    const g = e.target.closest && e.target.closest('[data-grip]'); if (!g || e.button > 0) return;
    const host = g.closest('.dc'), grid = $('#grid'); const x0 = e.clientX, y0 = e.clientY; let started = false, items, rects, from, to;
    const move = (ev) => {
      if (!started) { if (Math.abs(ev.clientX - x0) + Math.abs(ev.clientY - y0) < 4) return; started = true; S.dragging = true; items = $$('.dc', grid); from = items.indexOf(host); rects = items.map((n) => n.getBoundingClientRect()); to = from; host.classList.add('is-lifted'); items.forEach((n) => n !== host && n.classList.add('is-shift')); }
      const dx = ev.clientX - x0, dy = ev.clientY - y0; host.style.transform = `translate(${dx}px,${dy}px)`;
      const r0 = rects[from], cx = r0.left + r0.width / 2 + dx, cy = r0.top + r0.height / 2 + dy; let best = 1e18, t = from;
      rects.forEach((r, k) => { const d = (r.left + r.width / 2 - cx) ** 2 + (r.top + r.height / 2 - cy) ** 2; if (d < best) { best = d; t = k; } }); to = t;
      const order = items.map((_, k) => k).filter((k) => k !== from); order.splice(to, 0, from);
      order.forEach((orig, slot) => { if (orig === from) return; const a = rects[orig], b = rects[slot]; items[orig].style.transform = `translate(${b.left - a.left}px,${b.top - a.top}px)`; });
    };
    const up = () => {
      document.removeEventListener('pointermove', move, true); document.removeEventListener('pointerup', up, true);
      if (!started) return; items.forEach((n) => { n.classList.remove('is-shift', 'is-lifted'); n.style.transform = ''; });
      const keys = items.map((n) => n.dataset.key); const k = keys.splice(from, 1)[0]; keys.splice(to, 0, k); S.order = keys.concat(S.order.filter((x) => !keys.includes(x))); save(); saveTiles(); S.dragging = false; patchCards(S.st.cards);
    };
    document.addEventListener('pointermove', move, true); document.addEventListener('pointerup', up, true);
  });
  document.addEventListener('keydown', (e) => {
    const g = e.target.closest && e.target.closest('[data-grip]'); if (!g || !['ArrowUp', 'ArrowDown'].includes(e.key)) return; e.preventDefault();
    const key = g.closest('.dc').dataset.key, i = S.order.indexOf(key), j = i + (e.key === 'ArrowUp' ? -1 : 1); if (i < 0 || j < 0 || j >= S.order.length) return;
    [S.order[i], S.order[j]] = [S.order[j], S.order[i]]; save(); saveTiles(); patchCards(S.st.cards); const y = window.scrollY; const nb = $(`.dc[data-key="${CSS.escape(key)}"] [data-grip]`); if (nb) nb.focus({ preventScroll: true }); window.scrollTo(0, y);
  });
}


/* ---------- actions ---------- */
/* Earlier versions of the project: what the other Mac overwrote (read only: there is no put-back on the server, so the text says to copy values back by hand) */
document.addEventListener('toggle', async (e) => {
  const t = e.target; if (!t.matches || !t.matches('#pj-earlier') || !t.open) return;
  const host = $('#pj-earlier-body');
  try {
    const j = await api('/project/' + t.dataset.pid + '/earlier');
    const when = (s) => s ? madeAt(s) : '';
    host.innerHTML = j.versions.length
      ? `<p>These are versions that the other Mac replaced with a newer save. Nothing is lost. This list is read only: to bring a value back, type it into the project again.</p><div class="tw"><table><tr><th>Replaced</th><th>Saved on the Mac</th><th>Name</th><th>Client</th><th>GB per day</th><th>Notes</th></tr>${j.versions.map((v) => `<tr><td>${esc(when(v.kept_at))}</td><td>${esc(v.wslot == null ? '' : 'Mac ' + v.wslot)}</td><td>${esc(v.row.name || '')}</td><td>${esc(v.row.client || '')}</td><td>${esc(v.row.daily_gb == null ? '' : v.row.daily_gb)}</td><td>${esc(v.row.descr || v.row.notes || '')}</td></tr>`).join('')}</table></div>`
      : 'No earlier versions: nothing of this project was replaced by the other Mac.';
  } catch (err) { host.textContent = 'Could not load earlier versions: ' + err.message; }
}, true);
document.addEventListener('toggle', (e) => { const t = e.target; if (t.matches && t.matches('details[data-det]')) { t.open ? S.det.add(t.dataset.det) : S.det.delete(t.dataset.det); save(); } }, true);
document.addEventListener('change', (e) => { if (e.target.id === 'cm-g') { const o = e.target.selectedOptions[0], s = $('#cm-s'); if (o && s && o.dataset.serial) s.value = o.dataset.serial; } });
/* the "..." menus: one open at a time; Escape or a click anywhere else closes them (Escape returns focus to the button) */
document.addEventListener('toggle', (e) => { const t = e.target; if (t.matches && t.matches('details.mm') && t.open) $$('details.mm[open]').forEach((o) => { if (o !== t) o.open = false; }); }, true);
document.addEventListener('click', (e) => { $$('details.mm[open]').forEach((o) => { if (!o.contains(e.target)) o.open = false; }); });
document.addEventListener('keydown', (e) => { if (e.key !== 'Escape') return; const o = document.querySelector('details.mm[open]'); if (!o) return; o.open = false; const s = o.querySelector('summary'); if (s) s.focus(); e.stopPropagation(); }, true);
document.addEventListener('change', async (e) => { const k = e.target.dataset && e.target.dataset.set; if (k) { await act('/settings', { [k]: e.target.checked }, 'Saved'); } });
/* Telegram tier: completions and failures only (default) or everything. The bell always shows every alert. */
document.addEventListener('change', async (e) => { if (e.target.name !== 'tg-mode') return; const r = await act('/settings', { telegram_mode: e.target.value }, 'Saved'); if (!r) return show('alerts'); });
document.addEventListener('click', async (e) => {
  const b = e.target.closest('button') || e.target.closest('tr.rg-h'); if (!b) return; const a = b.dataset.a, id = b.dataset.id;          /* tr.rg-h: a report group header row jumps to its offload */
  if (b.id === 'proj') return;                                                                  /* the project switcher (projswitch.js) opens the menu */
  if (b.id === 'theme' || b.dataset.themeSet) return;
  if (b.closest('#stat') && window.DITMacs && DITMacs.click(b)) return;                                  /* a Mac icon: the popup with its Tailscale details (macs.js) */
  if (b.closest('#stat') || b.id === 'cbmore') { return openStatus($('#stp').hidden); }
  if (b.classList.contains('tab')) return b.dataset.v ? show(b.dataset.v) : undefined;      /* the phone's More button has no page: shell.js opens its sheet */
  if (b.dataset.go) return show(b.dataset.go);
  if (!a) return;
  const v = (s) => ($(s) || {}).value;
  switch (a) {
    case 'delproject': { const r = await act(`/project/${id}/delete`, {}); if (r) { undoBar('Project ' + b.dataset.label + ' deleted.', `/project/${id}/restore`); show(S.view); } return; }
    case 'delreport': { const r = await act(`/report/${id}/delete`, {}); if (r) { undoBar('Report ' + b.dataset.label + ' deleted.', `/report/${id}/restore`); show(S.view); } return; }
    case 'undoproject': { await act(`/project/${id}/restore`, {}, 'Restored'); return show(S.view); }
    case 'undoreport': { await act(`/report/${id}/restore`, {}, 'Restored'); return show(S.view); }
    case 'pause': return act(`/job/${id}/pause`, {}, 'Pausing');
    case 'retry': return act(`/job/${id}/retry`, {}, 'Retrying');
    case 'resolve': { const j = S.st.cards.find((c) => c.job_id == id); S.form = j ? { key: j.key } : { key: 'job' + id, standalone: true, job: +id }; if (!S.proj) { const p = S.st.project; if (p) S.proj = await api('/project/' + p.id); } if (S.view !== 'offload') await show('offload'); S.sig.clear(); patchCards(S.st.cards); return; }
    case 'resolvedet': { const r = await act(`/job/${id}/resolve-detected`, {}, 'Camera added and card filed'); if (r) { S.form = null; S.sig.clear(); } return; }
    case 'undoauto': { const r = await act(`/job/${id}/undo-auto-camera`, {}, 'Undone: the card is back under _UNRESOLVED'); if (r) { S.sig.clear(); } return; }
    case 'cancelform': S.form = null; S.sig.clear(); return patchCards(S.st.cards);
    case 'doresolve': { const r = await act(`/job/${id}/resolve`, { camera_id: +v('#rf-cam'), card_label: v('#rf-card'), operator: v('#rf-op'), write_id_file: $('#rf-id').checked }, 'Filed'); if (r) { S.form = null; S.sig.clear(); } return; }
    case 'rfaddcam': {
      /* EVERY value is read NOW, in the click, before the first await (fix/form-read-wt, 2026-11-11). An empty name takes the suggestion the field shows as its placeholder (Cam A, Cam B ...): that grey text looks typed. */
      const nmEl = $('#rf-new'), nm = ((nmEl && nmEl.value) || '').trim() || ((nmEl && nmEl.placeholder) || '').trim(); if (!nm) { toast('Type a camera name first, for example Cam A', 3500); return; }
      const p = S.st.project; if (!p) { toast('Pick a project in the Project tab first', 3500); return; }
      const pk = window.DITModelPick ? DITModelPick.read($('#rf-newm')) : { model_id: null, brand: '', model: (v('#rf-newm') || '').trim() };      /* picked from the list = its id is stored; typed text is kept as the model */
      const r = await act('/camera', { project_id: p.id, label: nm, gear_uid: null, brand: pk.brand, model: pk.model, body_serial: '', operator: '', formats: '', model_id: pk.model_id, lenses: [] }, 'Camera added');
      if (r && window.DITKeep) DITKeep.clear('rf-new', 'rf-newm');
      if (r) { S.proj = await api('/project/' + p.id); S.sig.clear(); patchCards(S.st.cards); const f = $('#rf-cam'); if (f) f.focus(); }
      return;
    }
    case 'assigntile': { const r = await act('/drive/assign', { drive_id: +id, project_id: S.st.project.id, role: b.dataset.role }, 'Assigned as Copy ' + b.dataset.role); if (r) { S.sig.clear(); patchCards(S.st.cards); } return; }
    case 'ejectask': S.ejectAsk = b.dataset.key; S.sig.clear(); patchCards(S.st.cards); { const g = $('[data-a="ejectgo"]'); if (g) g.focus(); } return;
    case 'ejectno': S.ejectAsk = null; S.sig.clear(); return patchCards(S.st.cards);
    case 'againask': S.againAsk = b.dataset.key; S.sig.clear(); patchCards(S.st.cards); { const g = $('[data-again-reason]'); if (g) g.focus(); } return;
    case 'againno': S.againAsk = null; S.sig.clear(); return patchCards(S.st.cards);
    case 'againgo': {
      const inp = b.closest('[data-again-form]') && b.closest('[data-again-form]').querySelector('[data-again-reason]'), why = inp ? inp.value.trim() : '';
      if (why.length < 3) { toast('Type a few words on why this card is copied again.', 4000); if (inp) inp.focus(); return; }
      const r = await act('/drives/' + encodeURIComponent(b.dataset.driveKey) + '/copy-again', { mount: b.dataset.mount, reason: why }, 'Copying again as a new roll');
      if (r) S.againAsk = null; S.sig.clear(); if (S.st) patchCards(S.st.cards); return r;
    }
    case 'discarddup': return askMsg('Remove this copy from both drives? The original is checked file by file first, and nothing is removed if it does not match.', 'Remove this unfinished duplicate',
      async () => { try { await api('/job/' + id + '/discard-duplicate', {}); } finally { await poll(); } }, 'Duplicate removed');
    case 'ejectgo': { S.ejectAsk = null; const r = await act('/volume/eject', { mount: b.dataset.mount }, b.dataset.name + ' ejected. You can pull it out.'); S.sig.clear(); if (S.st) patchCards(S.st.cards); return r; }
    case 'mountdrive': { b.disabled = true; try { const r = await api('/drive/mount', { key: b.dataset.key }); toast((r && r.text) || (b.dataset.name + ' is mounted.')); } catch (er) { toast(er.message, 6000); b.disabled = false; return; } for (const ms of [900, 2500, 6000]) setTimeout(() => { poll(); }, ms); return; }
    case 'prepare': return act('/drive/prepare', { mount: b.dataset.mount }, 'Drive prepared');
    case 'markcard': return act('/volume/mark-card', { mount: b.dataset.mount }, 'Treating it as a card');
    case 'dismiss': { for (const one of String(id).split(',')) { try { await api(`/alert/${one}/dismiss`, {}); } catch (e) { toast(e.message, 5000); } } return poll(); }
    case 'dismissa': { await act(`/alert/${id}/dismiss`, {}, 'Dismissed'); return show('alerts'); }
    case 'retryview': return show(S.view);
    case 'linkdetails': { if (window.DITMacs && DITMacs.openFor()) return; openStatus(true); const st = $('#stat'); const f = st && (st.querySelector('button') || st); if (f) f.focus(); return; }                  /* the link alert's Details: the same panel the header icon opens */
    case 'revtoggle': { const rows = [...document.querySelectorAll('tr.rv-old')].filter((r) => r.dataset.rvk === b.dataset.k); const open = !!rows.length && rows[0].hidden; rows.forEach((r) => { r.hidden = !open; }); b.setAttribute('aria-expanded', String(open)); return; }
    case 'gotojob': { await show('offload'); S.sig && S.sig.clear && S.sig.clear(); const r = document.querySelector(`tr[data-offrow="${id}"]`); if (r) { const dt = r.closest('details'); if (dt) dt.open = true; r.scrollIntoView({ block: 'center' }); r.classList.add('flash'); setTimeout(() => r.classList.remove('flash'), 2200); } else toast('That offload is not in the Earlier offloads list on this Mac.', 3500); return; }
    case 'makereport': return window.DITExport && window.DITExport.make().catch((e) => toast(e.message, 5000));
    case 'joblog': DITLinks.openPage('/api/job/' + id + '/log'); return;   /* REPORT-LINKS */
    case 'jobreport': { const j = await api('/reports'); const r = j.reports.filter((x) => x.ref === 'job' + id && x.fmt === 'html').sort((p, q) => q.rev - p.rev)[0]; if (r) DITLinks.openReport(r.id, 'html', r.name); else toast('No report yet');   /* REPORT-LINKS */ return; }
    case 'activate': await act('/project/active', { id: +id }, 'Active'); return show(S.view === 'project' ? 'project' : S.view);
    case 'newproject': {
      /* EVERY value is read NOW, before the first await: the name check is a network call and the page can be drawn again meanwhile (a tab revalidation), which empties the form
         (with the name typed). The same values are sent whatever happens to the DOM afterwards. */
      if (S.pjMaking) return;                                                              /* a double click is ONE create */
      const typed = String(v('#np') || '').trim(), client = v('#npc') || '', gb = +(v('#npg') || 200) || 200;
      const det = window.DITProjDetails ? DITProjDetails.read('pn') : undefined, host = $('#np');
      const mk = async (nm) => { const r = await act('/project', { name: nm, client, daily_gb: gb, details: det }, 'Project created'); if (r) { if (window.DITProjDetails && DITProjDetails.clearNewDraft) DITProjDetails.clearNewDraft(); for (const id of ['np', 'npc']) { const f = $('#' + id); if (f) f.value = ''; } show('project'); } };
      S.pjMaking = !!typed;
      try {
        const c = window.DITProjName ? await DITProjName.check(typed) : { ok: true, house: true, name: typed };
        if (c.empty) { toast(c.error, 5000); return; }
        if (!c.ok || !c.house) { DITProjName.on.project = mk; DITProjName.show('project', $('#np') || host, c); return; }       /* not house style / unusable folder: one line, the formatted name, two buttons */
        await mk(typed);
      } finally { S.pjMaking = false; }
      return;
    }
    case 'addday': { await act('/day', { project_id: S.st.project.id }, 'Day added'); return show('project'); }
    case 'assign': { await act('/drive/assign', { drive_id: +v('#as-d'), project_id: S.st.project.id, role: v('#as-r') }, 'Assigned'); return show('project'); }
    case 'addcam': {
      const g = v('#cm-g'), lab = (v('#cm-l') || '').trim() || (($('#cm-l') || {}).placeholder || '').trim(), ids = ['cm-l', 'cm-mp', 'cm-g', 'cm-s', 'cm-o', 'cm-f', 'cm-lens'], ser = v('#cm-s'), opr = v('#cm-o'), fmt = v('#cm-f'), lens = v('#cm-lens');      /* all read in the click; an empty name takes the placeholder suggestion */
      const pk = $('#cm-mp') && window.DITModelPick ? DITModelPick.read($('#cm-mp')) : { model_id: v('#cm-mod') || null, brand: v('#cm-b') || '', model: v('#cm-m') || '' };
      const r = await act('/camera', { project_id: S.st.project.id, label: lab, gear_uid: g || null, brand: pk.brand, model: pk.model, body_serial: ser, operator: opr, formats: fmt, model_id: pk.model_id, lenses: lens ? [lens] : [] }, 'Camera added');
      if (r) { if (window.DITKeep) DITKeep.clear(...ids); show('project'); }
      return;
    }
    case 'gearrefresh': { const r = await act('/gear/refresh', {}); toast(r && r.ok ? r.n + ' gear items loaded' : 'The gear list could not be reached: using the saved one'); return show('setup'); }
    case 'buildproj': return act('/report/build', { level: 'project', id: +id }, 'Report built');
    case 'buildday': return act('/report/build', { level: 'day', id: +id }, 'Report built');
    case 'closeday': {
      if (window.DITSafety && !(await DITSafety.beforeClose(+id))) return;                    /* the in-page list of what is still open; nothing blocks unless the setting says so */
      const dn = S.st && S.st.day && S.st.day.id == id ? 'Day D' + String(S.st.day.n).padStart(2, '0') + ' closed.' : 'Day closed.';
      const go = async (force) => { try { await api('/day/close', force ? { id: +id, force: true } : { id: +id }); toast(dn); await poll(); return true; } catch (e) { if (!e.canForce) toast(e.message, 5000); return e; } };
      const r = await go(false);
      if (r === true) return show('reports');
      if (r && r.canForce) {                       /* a refusal, shown in the page (in-page dialog, nothing behind it moves) with the way to overrule it */
        const d = KIT.dialog({ title: 'This day is not ready to close', html: `<p id="cd-why" role="alert">${esc(r.message)}</p><div class="dlg-foot"><button type="button" class="btn" data-cd="no">Not now</button><button type="button" class="btn pri" data-cd="force">Close the day anyway</button></div>` });
        d.el.addEventListener('click', async (ev) => { const b = ev.target.closest('[data-cd]'); if (!b) return; if (b.dataset.cd === 'no') return d.close(); b.disabled = true; const r2 = await go(true); d.close(); if (r2 === true) show('reports'); });
      }
      return;
    }
    case 'reverifyday': { $('#rvres').textContent = 'Reading every verified file again on every connected copy...'; const r = await act('/reverify', { day_id: +id }); $('#rvres').textContent = r ? `Checked ${r.checked} files: ${r.bad.length ? r.bad.length + ' problem(s): ' + r.bad.slice(0, 3).join('; ') : 'all match the recorded checksums'}${r.missing.length ? ' · ' + r.missing.join('; ') : ''}` : ''; return; }   /* read-ok: r is the server's answer (r.checked = a file count), not a form field */
  }
});
/* the rail: Up / Down on a desktop (it is a column), Left / Right on a phone (it is a row); only the tabs that are on screen */
$('#tabs').addEventListener('keydown', (e) => {
  const fwd = ['ArrowRight', 'ArrowDown'].includes(e.key), back = ['ArrowLeft', 'ArrowUp'].includes(e.key); if (!fwd && !back) return;
  const t = $$('.tab:not(.tab-more)').filter((x) => x.offsetParent !== null); if (!t.length) return;
  const i = Math.max(0, t.indexOf(document.activeElement) < 0 ? t.findIndex((x) => x.getAttribute('aria-selected') === 'true') : t.indexOf(document.activeElement));
  e.preventDefault(); const n = t[(i + (fwd ? 1 : t.length - 1)) % t.length]; n.focus(); n.click();
});
document.addEventListener('mousedown', (e) => { if (!$('#stp').hidden && !e.target.closest('#stp,#stat,#cbmore')) closeStatus(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#stp').hidden) { closeStatus(); { const s = $('#stat'); (s.querySelector('button') || s).focus(); } } });
