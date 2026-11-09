'use strict';
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const S = { view: 'offload', st: null, ro: false, det: new Set(), form: null, order: [], dragging: false, sig: new Map(), okAt: 0, down: false };
try { S.order = JSON.parse(localStorage.getItem('dit-order') || '[]'); S.det = new Set(JSON.parse(localStorage.getItem('dit-det') || '[]')); S.view = localStorage.getItem('dit-view') || 'offload'; } catch (e) {}
const save = () => { try { localStorage.setItem('dit-order', JSON.stringify(S.order)); localStorage.setItem('dit-det', JSON.stringify([...S.det])); localStorage.setItem('dit-view', S.view); } catch (e) {} };
const fb = (n) => { n = +n || 0; const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return (i ? n.toFixed(n < 10 ? 2 : 1) : n) + ' ' + u[i]; };
const eta = (s) => s == null ? '' : s < 90 ? s + ' s' : Math.round(s / 60) + ' min';
const CHECK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
async function api(path, body) {
  const r = await fetch('/api' + path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { if (r.status === 403) { S.ro = true; $('#rob').hidden = false; } const er = new Error(j.error || r.statusText); er.canForce = !!j.can_force; throw er; }
  return j;
}
const act = async (path, body, msg) => { try { const r = await api(path, body || {}); if (msg) toast(msg); await poll(); return r; } catch (e) { toast(e.message, 5000); } };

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
const delBtn = (kind, id, label) => (S.st && S.st.dual && !S.ro) ? `<button class="btn ghost" data-a="del${kind}" data-id="${id}" data-label="${esc(label)}">Delete</button>` : '';
async function deletedList() {
  if (!(S.st && S.st.dual)) return '';
  const d = await api('/trash').catch(() => ({ projects: [], reports: [] }));
  if (!d.projects.length && !d.reports.length) return '';
  return `<h2 class="sec">Deleted (can be restored)</h2><div class="panel">${d.projects.map((p) => `<div class="row"><span>Project ${esc(p.name)} · deleted ${esc(deletedWhen(p.deleted_at))}<span class="muted small" data-del-note> Its offloads are hidden until you restore it.${p.unfinished_visible > 0 ? ' ' + p.unfinished_visible + (p.unfinished_visible === 1 ? ' unfinished offload is' : ' unfinished offloads are') + ' still shown.' : ''}</span></span>${S.ro ? '' : `<button class="btn" data-a="undoproject" data-id="${p.id}">Restore</button>`}</div>`).join('')}${d.reports.map((r) => `<div class="row"><span>Report ${esc(r.level)} ${esc(r.ref)} r${r.rev} (${esc(r.fmts)}) · deleted ${esc(r.deleted_at)}</span>${S.ro ? '' : `<button class="btn" data-a="undoreport" data-id="${r.id}">Restore</button>`}</div>`).join('')}</div>`;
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
function cls(c) { return c.safe ? 'safe' : (c.state === 'one_copy' || c.state === 'attention' || c.state === 'mhl_error' || c.state === 'failed' || c.state === 'blocked') ? 'badc' : (c.state === 'paused' || c.state === 'waiting' || c.identity === 'unresolved') ? 'warnc' : ''; }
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
  if (!p) return c.state === 'done' ? `<span class="bar ok" ${barA(100, 'Copy complete')}><i style="width:100%"></i></span>` : '';
  return `<div><span class="bar" ${barA(p.frac * 100, (p.phase || 'Copy') + ' progress')}><i data-prog style="width:${Math.round(p.frac * 100)}%"></i></span><div class="where" data-ptxt>${esc(p.phase)} · ${Math.round(p.frac * 100)}% · ${fb(p.speed)}/s${p.eta != null ? ' · about ' + eta(p.eta) : ''} · file ${p.files_done}/${p.files_total}</div></div>`;
}
function evidence(c) {
  const ev = (c.evidence || []);
  const rows = [['Identity', c.identity === 'unresolved' ? 'copied, identity needs you' : 'resolved'], ['Why', c.identity_reason], ['Decision', c.decision && c.decision.reason]].concat(ev.map((e) => [e.kind + ' / ' + e.field, e.value + ' (' + e.source + ')']));
  return `<details class="sec2" data-det="${esc(c.key)}"${S.det.has(c.key) ? ' open' : ''}><summary>Details</summary><dl class="kv">${rows.filter((r) => r[1]).map((r) => `<dt>${esc(r[0])}</dt><dd>${esc(r[1])}</dd>`).join('')}<dt>Card</dt><dd>${esc(c.name)} ${c.serial ? '· ' + esc(c.serial) : ''} ${c.capacity ? '· ' + fb(c.capacity) : ''}</dd><dt>Mounted</dt><dd>${c.read_only ? 'read-only' : 'read-write (could not be made read-only; it is only ever opened read-only)'}</dd></dl></details>`;
}
/* Eject with a short inline confirm (no native dialog): first click asks, second click ejects. The server refuses anything that is not safe. */
function ejectBtn(key, mount, name, label, ask) {
  if (S.ejectAsk === key) return `<span class="ejask" role="group" aria-label="Confirm eject"><b>${ask ? esc(ask) : 'Eject ' + esc(name) + '?'}</b><button class="btn pri" data-a="ejectgo" data-mount="${esc(mount)}" data-name="${esc(name)}">Eject</button><button class="btn" data-a="ejectno">Keep it in</button></span>`;
  return `<button class="btn" data-a="ejectask" data-key="${esc(key)}" title="Unmounts it so you can pull it out. Nothing is erased.">${label}</button>`;
}
function cardCard(c) {
  const title = c.camera ? `${esc(c.camera)}${c.card_label ? ' · ' + esc(c.card_label) : ''}${c.roll ? ' · roll ' + esc(c.roll) : ''}` : esc(c.name);
  const who = [c.operator, c.camera_model && c.camera_model.trim(), c.camera_code].filter(Boolean).join(' · ');
  const st = c.safe ? 'ok' : (c.unsafe || c.state === 'failed' || c.state === 'blocked') ? 'bad' : 'warn';
  let notes = '';
  if (c.state === 'one_copy') notes += `<div class="note bad"><b>One copy only. Not safe to eject or format yet.</b> ${esc(c.reason || '')} It completes by itself when the missing drive is plugged in.</div>`;
  if (c.state === 'mhl_error') notes += '<div class="note bad"><b>Do not format this card yet.</b> Both copies are verified. Only the MHL file needs redoing.</div>';
  else if (c.state === 'attention') notes += `<div class="note bad">${esc(c.reason || '')}</div>`;
  if (c.state === 'waiting') notes += `<div class="note">${esc(c.reason || 'Waiting for a backup drive')}. It starts by itself when one is plugged in.</div>`;
  if (c.state === 'paused' || c.state === 'blocked') notes += `<div class="note">${esc(c.reason || '')}</div>`;
  if (c.detected && c.detected.line) notes += detectedHtml(c.detected, c.family);
  if (c.identity === 'unresolved') notes += `<div class="note"><b>Copied, identity needs you.</b> ${esc(c.identity_reason || '')} Filed under _UNRESOLVED on both drives until you choose.</div>`;
  /* the card-safety and sound-sync alert kinds live in the alerts drawer and in the tile's fixed row and chips: never as a note block (the tile must not grow or shrink when one is raised) */
  const TILE_QUIET = ['one_copy', 'unresolved_identity', 'safe', 'decode_failed', 'decode_warn', 'clearance_withdrawn', 'clearance_invalid', 'gaps_open', 'gaps_at_close', 'sync_unmatched_picture', 'sync_unmatched_sound', 'sync_waiting', 'sync_drift', 'sync_tc_jam', 'sync_not_placed'];
  (c.alerts || []).filter((a) => !TILE_QUIET.includes(a.kind)).forEach((a) => { notes += `<div class="note ${a.level === 'bad' ? 'bad' : ''}">${esc(a.text)}</div>`; });
  if (window.DITSafety) notes += DITSafety.replug(c);
  const decodePending = !!(c.decode && c.decode.pending > 0);
  const btn = [];
  if (!S.ro) {
    if (c.state === 'running') btn.push(`<button class="btn" data-a="pause" data-id="${c.job_id}">Pause</button>`);
    if (['paused', 'blocked', 'failed', 'one_copy', 'attention', 'mhl_error', 'waiting'].includes(c.state)) btn.push(`<button class="btn${c.state === 'mhl_error' ? ' pri' : ''}" data-a="retry" data-id="${c.job_id}">${c.state === 'mhl_error' ? 'Retry MHL' : 'Retry'}</button>`);
    if (c.can_resolve) btn.push(`<button class="btn pri" data-a="resolve" data-id="${c.job_id}">Choose camera</button>`);
  }
  if (c.job_id && !S.ro) btn.push(`<button class="btn" data-a="mkproxy" data-id="${c.job_id}" title="Make proxies or dailies of this card">Proxies</button>`);
  if (c.job_id) btn.push(`<button class="btn" data-a="jobreport" data-id="${c.job_id}">Report</button><button class="btn" data-a="joblog" data-id="${c.job_id}">Log</button>`);
  if (c.safe && c.mount && !S.ro) btn.push(ejectBtn(c.key, c.mount, c.name, 'Eject card', decodePending && window.SAFE_T ? SAFE_T.decodeEjectAsk : ''));      /* the last step of the shoot day: only on a verified card (review ux-shoot-day-04) */
  const cl = camLetter(c.camera);
  return `<article class="dc ${cls(c)}" data-key="${esc(c.key)}"><h3><button class="grip" data-grip aria-label="Drag to reorder; Up and Down keys also move it"><i></i><i></i><i></i></button>${cl ? `<i class="sw lg cam-${cl}" title="Camera ${cl}"></i>` : ''}${title}<span class="chip">card</span>${delChip(c)}</h3>
  <div class="where">${esc(who)}${who ? ' · ' : ''}${esc(c.name)}${c.family ? ' · ' + esc(c.family) : ''}</div>
  <div class="state ${c.safe ? 'safe' : st}">${c.safe ? CHECK + 'Verified: safe to eject' : esc(c.label || '')}</div>${progHtml(c)}${c.copies && c.copies.length ? copiesHtml(c) : ''}${window.DITSafety ? DITSafety.tile(c) : ''}${notes}${evidence(c)}
  <div class="foot"><span class="grow">${c.files != null ? c.files + ' files · ' + fb(c.bytes) : ''}</span>${btn.join('')}</div>${S.form && S.form.key === c.key ? resolveForm(c) : ''}</article>`;
}
function driveCard(c) {
  const free = c.free != null ? c.free : null, pct = c.capacity && free != null ? Math.round((1 - free / c.capacity) * 100) : null;
  const tone = c.state === 'Assigned' ? 'ok' : (c.state === 'Not attached' || c.state === 'Full' || c.state.startsWith('Belongs')) ? 'warn' : '';
  const btn = [];
  const tgtOff = c.target_allowed === false;                                    /* system drive: the server says it can never be a backup drive */
  if (!S.ro && c.attached && c.state.startsWith('Not proven')) btn.push(`<button class="btn" data-a="prepare" data-mount="${esc(c.mount)}"${tgtOff ? ' disabled' : ''}>Prepare drive</button>`);
  /* the next step after "Use as a backup drive": say which copy it is, right here (review ux-shoot-day-05) */
  const assignable = !S.ro && c.attached && c.state === 'Unassigned' && S.st && S.st.project;
  if (assignable) ['A', 'B'].forEach((r) => { const h = ((S.st.cards || []).find((x) => x.type === 'drive' && x.role === r && x.drive_id !== c.drive_id)); btn.push(`<button class="btn${h ? '' : ' pri'}" data-a="assigntile" data-id="${c.drive_id}" data-role="${r}" title="${h ? 'Replaces ' + esc(h.name) + ' as Copy ' + r : 'Offloads are copied onto this drive'}">Use as Copy ${r}${h ? ' (replaces ' + esc(h.name) + ')' : ''}</button>`); });
  if (!S.ro && c.attached && c.mount && c.state !== 'Not attached') btn.push(ejectBtn(c.key, c.mount, c.name, 'Eject drive'));
  /* calc-layout: wide landscape card (dm = name + chips, ds = status, foot = actions), names on one line via nmHtml (layout.js) */
  return `<article class="dc dr" data-key="${esc(c.key)}"><div class="dm"><h3><button class="grip" data-grip aria-label="Drag to reorder"><i></i><i></i><i></i></button>${nmHtml(c.name)}${c.role ? `<span class="chip ok">Copy ${esc(c.role)}</span>` : ''}<span class="chip">drive</span></h3></div>
  <div class="ds"><div class="state ${tone}">${esc(c.state)}</div>
  ${pct != null ? `<span class="bar ${pct > 90 ? 'warn' : ''}" ${barA(pct, 'Space used on ' + c.name)}><i style="width:${pct}%"></i></span><div class="where">${fb(free)} free of ${fb(c.capacity)}${c.days_left != null ? ` · about ${c.days_left} shooting day${c.days_left === 1 ? '' : 's'} left${c.days_estimate ? ' (estimate)' : ''}` : ''}</div>` : ''}
  ${assignable ? '<div class="note info">This drive is not used yet. Choose Copy A or Copy B and every offload is copied onto it.</div>' : (c.state === 'Unassigned' && !S.ro && c.attached ? '<div class="note info">Pick or create a project in Setup, then choose Copy A or Copy B for this drive.</div>' : '')}
  ${tgtOff ? `<div class="dv-block" role="note" data-tgt-why>${esc(c.target_blocked_why || 'This is a system drive, so it can never be a backup drive.')}</div>` : ''}
  ${c.state === 'Not attached' ? '<div class="note">Plug this drive in: it is assigned to the active project. Work that needs it waits or runs on the other copy.</div>' : ''}
  ${(c.other_projects || []).length ? `<div class="note">Belongs to ${esc(c.other_projects.join(', '))}. It is not used for this project.</div>` : ''}
  <details class="sec2" data-det="${esc(c.key)}"${S.det.has(c.key) ? ' open' : ''}><summary>Details</summary><dl class="kv"><dt>Serial</dt><dd>${esc(c.serial || 'not readable')}</dd><dt>Volume UUID</dt><dd>${esc(c.uuid || '')}</dd>${(c.used_by || []).map((u) => `<dt>${nmHtml(u.project)}</dt><dd>Copy ${esc(u.role)} · ${fb(u.bytes)} used</dd>`).join('')}</dl></details></div>
  <div class="foot">${btn.join('')}</div></article>`;
}
function otherCard(c) {
  /* calc-layout: plain words; "This is a camera card" is never offered on 2T5-* / 4TE* / marker drives (neverCard, layout.js; the server refuses it too) */
  const remembered = /not prepared/i.test(c.why || ''), never = c.never_card || neverCard(c);
  const why = remembered ? 'Backup drive, not set up yet.' : (c.why || '') + '.';
  const tgtOff = c.target_allowed === false;
  const acts = S.ro ? '' : `${never || remembered ? '' : `<button class="btn" data-a="markcard" data-mount="${esc(c.mount)}">This is a camera card</button>`}<button class="btn" data-a="prepare" data-mount="${esc(c.mount)}"${tgtOff ? ' disabled' : ''}>${remembered ? 'Set up' : 'Use as backup drive'}</button>`;
  return `<article class="dc dr" data-key="${esc(c.key)}"><div class="dm"><h3><button class="grip" data-grip aria-label="Drag to reorder"><i></i><i></i><i></i></button>${nmHtml(c.name)}<span class="chip">unknown drive</span></h3></div>
  <div class="ds"><div class="where">${esc(why)} ${fb(c.capacity)}. Nothing was done to it.</div>${tgtOff ? `<div class="dv-block" role="note" data-tgt-why>${esc(c.target_blocked_why || 'This is a system drive, so it can never be a backup drive.')}</div>` : ''}</div>
  <div class="foot">${acts}</div></article>`;
}
function resolveForm(c) {
  const cams = (S.proj && S.proj.cameras) || [];
  if (!cams.length) return `<div class="panel" data-form><b>Which camera is this card from?</b><div class="note info">This project has no camera yet. Add one here, then file the card under it.</div>
  <div class="row"><label class="f">Camera name<input id="rf-new" placeholder="Cam A" size="10"></label><label class="f">Model (optional)<input id="rf-newm" placeholder="FX6" size="10"></label><button class="btn pri" data-a="rfaddcam">Add camera</button><button class="btn" data-a="cancelform">Cancel</button></div></div>`;
  return `<div class="panel" data-form><b>Which camera is this card from?</b><div class="row"><label class="f">Camera<select id="rf-cam">${cams.map((x) => `<option value="${x.id}">${esc(x.label)} ${esc(x.model || '')}</option>`).join('')}</select></label>
  <label class="f">Card label<input id="rf-card" placeholder="B02" size="8"></label><label class="f">Operator<input id="rf-op" placeholder="optional" size="12"></label></div>
  <label class="chk"><input type="checkbox" id="rf-id"> also write a small ID file to this card (the only write that can ever reach a card)</label>
  <div class="row"><button class="btn pri" data-a="doresolve" data-id="${c.job_id}">File it</button><button class="btn" data-a="cancelform">Cancel</button></div>
  <div class="where">Filing renames the folders on both drives. Checksums stay; nothing is copied again.</div></div>`;
}
const render1 = (c) => c.type === 'card' ? cardCard(c) : c.type === 'drive' ? driveCard(c) : otherCard(c);
const sigOf = (c) => { const o = JSON.parse(JSON.stringify(c)); delete o.clearance; delete o.decode_chip; delete o.gap_chip; o.hasSafety = !!c.clearance; if (o.decode) o.decode = { pending: o.decode.pending > 0 }; if (o.progress) { delete o.progress.frac; delete o.progress.speed; delete o.progress.eta; delete o.progress.files_done; delete o.progress.current; delete o.progress.bytes_copied; } return JSON.stringify(o) + (S.form ? S.form.key : '') + S.ro + (S.ejectAsk === c.key ? 'E' : '') + (c.type === 'drive' ? slotHolders() : '') + (S.form && S.form.key === c.key ? ((S.proj && S.proj.cameras) || []).length : ''); };
const slotHolders = () => ((S.st && S.st.cards) || []).filter((x) => x.type === 'drive' && x.role).map((x) => x.role + x.drive_id).join(',') + ((S.st && S.st.project) ? 'p' + S.st.project.id : '');
function orderCards(cards) {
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
  const list = orderCards(cards), keep = new Set(list.map((c) => c.key)); grid.classList.toggle('many', list.length >= 4);
  $$('.dc', grid).forEach((n) => { if (!keep.has(n.dataset.key)) n.remove(); });
  list.forEach((c, i) => {
    let n = $(`.dc[data-key="${CSS.escape(c.key)}"]`, grid); const sg = sigOf(c);
    if (!n || S.sig.get(c.key) !== sg) {
      const t = document.createElement('div'); t.innerHTML = render1(c).trim(); const nn = t.firstChild;
      if (n) {
        if (S.dragging) return;
        const fa = n.contains(document.activeElement) && document.activeElement.dataset ? document.activeElement : null;      /* keep keyboard focus on the same control after the tile is rebuilt */
        const fk = fa ? (fa.dataset.a ? `[data-a="${fa.dataset.a}"]${fa.dataset.sec ? `[data-sec="${fa.dataset.sec}"]` : ''}` : fa.matches('summary') ? 'summary' : '') : '';
        grid.replaceChild(nn, n);
        if (fk) { const f2 = nn.querySelector(fk); if (f2) f2.focus({ preventScroll: true }); }
      } else grid.appendChild(nn);
      n = nn; S.sig.set(c.key, sg);
    } else if (c.progress) {                                  // progress only: no re-render, no flicker
      const b = $('[data-prog]', n), tx = $('[data-ptxt]', n), p = c.progress;
      if (b) { b.style.width = Math.round(p.frac * 100) + '%'; if (b.parentNode) b.parentNode.setAttribute('aria-valuenow', Math.round(p.frac * 100)); }
      if (tx) tx.textContent = `${p.phase} · ${Math.round(p.frac * 100)}% · ${fb(p.speed)}/s${p.eta != null ? ' · about ' + eta(p.eta) : ''} · file ${p.files_done}/${p.files_total}`;
    }
    if (window.DITSafety && c.type === 'card') DITSafety.patchTile(n, c);                      /* the clearance row and the two chips change in place */
    const at = grid.children[i]; if (at !== n && !S.dragging) grid.insertBefore(n, at || null);
  });
  if (window.DITSafety) DITSafety.dayChip();
  if (!list.length && !$('#empty')) grid.insertAdjacentHTML('beforebegin', '<div class="panel" id="empty">Plug in a camera card or a backup drive. That is all it takes.</div>');
  if (list.length && $('#empty')) $('#empty').remove();
}


/* ---------- views ---------- */
async function viewOffload() {
  const m = $('#main'); if (!S.st) await poll(); const st = S.st;
  m.innerHTML = `<div class="pgh"><h1 style="margin:0;font-size:var(--t4)">Offload</h1><span class="chip sf-day" id="sf-day" title="Cards of this shooting day that are verified and signed off as cleared to format in the camera"></span><span class="pulse" id="pulse" role="status"><i></i><span id="pulse-t">Live</span></span></div><div id="livemain"></div><div id="banner"></div>
    <h2 class="sec" id="cards-h">Cards and drives</h2><div class="grid" id="grid"></div><h2 class="sec">Earlier offloads</h2><div class="muted small hid-line" id="hid-line" style="visibility:hidden"><span id="hid-t">&nbsp;</span> <button type="button" class="btn link" id="hid-b" data-a="hidtoggle" aria-controls="hid-rows" aria-expanded="false" tabindex="-1">Show</button></div><div id="hid-rows"></div><div id="recent"></div>`;
  $('#hid-b').onclick = hidToggle;
  S.sig.clear(); patchCards(st.cards); recent(st); banner(st); if (S.showHidden) hidRows();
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
  return `<tr${hidden ? ' data-hidden-row' : ''}><td>${esc(c.camera || 'UNRESOLVED')}</td><td>${esc(c.card_label || c.source_name)}</td><td>${esc(c.roll || '')}</td><td>${c.files}</td><td>${fb(c.bytes)}</td><td>${esc(c.label)}${c.identity === 'unresolved' && !hidden ? ' · identity needs you' : ''}${hidden ? `<span class="chip del-chip" data-del-chip title="${esc(c.project_name ? 'Project ' + c.project_name + (c.deleted_at ? ', deleted ' + deletedWhen(c.deleted_at) : '') : 'Deleted project')}">Deleted project</span>` : delChip(c)}</td><td>${esc(c.clearance ? c.clearance.text : '')}</td><td>${ro}${c.clearance && c.clearance.state !== 'not_ready' ? `<button class="btn" data-a="clearance" data-id="${c.job_id}">Clearance</button>` : ''}<button class="btn" data-a="jobreport" data-id="${c.job_id}">Report</button></td></tr>`;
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
async function viewReports() {
  const j = await api('/reports'); const by = {};
  j.reports.forEach((r) => { const k = r.level + ' · ' + r.ref; (by[k] = by[k] || []).push(r); });
  const proj = S.st.project, day = S.st.day;
  const rows = Object.entries(by).map(([k, rs]) => { const rev = Math.max(...rs.map((r) => r.rev)); const lr = rs.find((r) => r.rev === rev); const nm = lr.title || k; return `<tr><td><b>${esc(nm)}</b></td><td>${rev > 1 ? 'Revision ' + rev + ' (earlier ones kept)' : 'First version'}</td><td>${DITLinks.buttons(rs.filter((r) => r.rev === rev), nm + ' r' + rev) /* REPORT-LINKS */}</td><td title="${esc(rs[0].created)}">${esc(madeAt(rs[0].created))}</td><td>${delBtn('report', lr.id, nm + ' r' + rev)}</td></tr>`; }).join('');
  $('#main').innerHTML = `<div class="row" style="margin-top:0">${S.ro ? '' : '<button class="btn pri big" id="mk-open" data-a="makereport">Make report</button><button class="btn big" id="nle-open" data-a="nle" title="Video + synced sound to Final Cut, Premiere, Resolve, Avid or an EDL">Export to NLE</button>'}${S.ro ? '' : `${day ? `<button class="btn big" data-a="closeday" data-id="${day.id}" title="Report, handover folder and summary for the day">Close day</button><button class="btn big" data-a="reverifyday" data-id="${day.id}" title="Read every verified file again and compare it with the MHL">Re-check day</button>` : ''}`}</div>
  <div id="mkres" class="mklist"></div><div class="muted" id="rvres" role="status"></div>
  <h2 class="sec">Made reports</h2>${rows ? `<table><tr><th>Report</th><th>Revision</th><th>Open</th><th>Made</th><th></th></tr>${rows}</table>` : `<div class="panel list-empty">No reports yet. Press <b>Make report</b>, or offload a card: the first one builds a report by itself.</div>`}${await deletedList()}`;
}
async function viewSetup() {
  const pr = await api("/projects"); const cur = S.st.project;
  const det = cur ? await api('/project/' + cur.id) : null; S.proj = det; const gear = await api('/gear'); const cat = await api('/camera-catalogue');
  const cams = gear.gear.filter((g) => g.grp === 'Cameras'), lenses = gear.gear.filter((g) => g.grp === 'Lenses'), media = gear.gear.filter((g) => ['Media', 'Cards'].includes(g.grp));
  const disabled = S.ro ? 'disabled' : '';
  $("#main").innerHTML = `${window.DITReady ? DITReady.panel() : ""}<h2 class="sec">Project</h2><div class="panel"><div class="row">${pr.projects.map((p) => `<span class="row"><button class="btn ${cur && cur.id === p.id ? 'pri' : ''}" data-a="activate" data-id="${p.id}">${esc(p.name)}</button>${delBtn('project', p.id, p.name)}</span>`).join('') || '<span class="muted">No project yet.</span>'}</div>
  ${cur && S.st.dual ? `<details class="sec2" id="pj-earlier" data-pid="${cur.id}"><summary>Earlier versions of this project</summary><div class="small muted" id="pj-earlier-body">Loading...</div></details>` : ''}
  <div class="row"><label class="f">New project name<input id="np" size="34" placeholder="2026-11-CLIENT-DESCRIPTION"></label><label class="f">Client<input id="npc" size="14"></label><label class="f">GB per shooting day (estimate)<input id="npg" size="6" value="200"></label><button class="btn pri" data-a="newproject" ${disabled}>Create and use</button></div></div>
  ${cur ? `<h2 class="sec">Shooting days · ${esc(cur.name)}</h2><div class="panel"><div class="row">${det.days.map((d) => `<span class="chip ${d.status === 'open' ? 'ok' : ''}">D${String(d.n).padStart(2, '0')} ${esc(d.date)} · ${d.cards} cards · ${esc(d.status)}</span>`).join('')}<button class="btn" data-a="addday" ${disabled}>Add today's shooting day</button></div><div class="muted">A first card also opens today's day by itself.</div></div>
  <h2 class="sec">Backup drives</h2><div class="panel"><div class="row">${[...det.drives].map((d) => `<span class="chip ok">Copy ${esc(d.role)}: ${esc(d.name)}</span>`).join('') || '<span class="muted">No drive assigned yet.</span>'}</div>
  <div class="row"><label class="f">Drive<select id="as-d">${S.st.cards.filter((c) => c.type === 'drive').map((c) => `<option value="${c.drive_id}">${esc(c.name)} ${c.attached ? '' : '(not attached)'}</option>`).join('')}</select></label><label class="f">Role<select id="as-r"><option>A</option><option>B</option></select></label><button class="btn" data-a="assign" ${disabled}>Assign to this project</button></div><div class="muted">Plug a new drive in and choose "Use as a backup drive" when it asks. Then pick Copy A or Copy B here, or press the same button on its card on the Offload page. A drive that says "Not proven" first needs Prepare drive on its card (it writes one small marker file, on your click).</div></div>
  <h2 class="sec">Cameras (gear list, kept on this Mac)</h2><div class="panel">${det.cameras.length ? `<table><tr><th>Camera</th><th>Asset</th><th>Brand / model</th><th>Body serial</th><th>Operator</th><th>Formats / color</th><th>Lenses</th></tr>${det.cameras.map((c) => `<tr><td>${esc(c.label)}</td><td>${esc(c.gear ? c.gear.code || c.gear.uid : '')}</td><td>${esc(c.brand || '')} ${esc(c.model || '')}</td><td>${esc(c.body_serial || '')}</td><td>${esc(c.operator || '')}</td><td>${esc(c.formats || '')} ${esc(c.colour || '')}</td><td>${c.lenses.map((l) => esc(l.name)).join(', ')}</td></tr>`).join('')}</table>` : '<div class="muted">No cameras yet. Add one below.</div>'}
  <div class="row"><label class="f">Name<input id="cm-l" placeholder="Cam A" size="8"></label><label class="f">Camera model<select id="cm-mod"><option value="">not in the list</option>${cat.models.map((m) => `<option value="${esc(m.id)}">${esc(m.brand)} ${esc(m.model)}</option>`).join('')}</select></label><label class="f">Gear item (fills the serial)<select id="cm-g"><option value="">none</option>${cams.map((g) => `<option value="${esc(g.uid)}" data-serial="${esc(g.serial || '')}">${esc(g.code || g.uid)} ${esc(g.name)}${g.serial ? ' · ' + esc(g.serial) : ''}</option>`).join('')}</select></label><label class="f">Brand<input id="cm-b" size="9"></label><label class="f">Model<input id="cm-m" size="12"></label><label class="f">Body serial (optional)<input id="cm-s" size="12" placeholder="read from the clips"></label><label class="f">Operator<input id="cm-o" size="10"></label><label class="f">Native formats / log<input id="cm-f" size="16" placeholder="XAVC-I, S-Log3"></label><label class="f">Lens<select id="cm-lens"><option value="">none</option>${lenses.map((g) => `<option value="${esc(g.uid)}">${esc(g.code || g.uid)} ${esc(g.name)}</option>`).join('')}</select></label><button class="btn pri" data-a="addcam" ${disabled}>Add camera</button></div></div>
  <h2 class="sec">Camera models (built in)</h2><details class="panel sec2"><summary>Show the ${cat.models.length} models we know</summary><table><tr><th>Model</th><th>Gear items (serial)</th><th>Card slots</th><th>File systems</th><th>HFS+</th><th>Split / spanned clips</th><th>Rule</th><th>Evidence</th></tr>${cat.models.map((m) => `<tr><td>${esc(m.brand)} ${esc(m.model)}</td><td>${m.units.length ? m.units.map((o) => esc(o.code || o.uid) + ' · ' + (o.serial ? esc(o.serial) : '<span class="muted">no serial in the gear list</span>')).join('<br>') : ''}</td><td>${esc(m.slots)}</td><td>${esc(m.fs)}</td><td>${m.hfs ? 'yes' : 'no'}</td><td>${esc(m.split)}</td><td>${esc(m.rule)}</td><td>${Object.entries(m.ev).map(([k, x]) => esc(k) + ': ' + esc(x)).join('<br>')}</td></tr>`).join('')}</table><div class="muted small">Evidence words: official doc, sample file, unverified. No real camera sample has been opened yet.</div></details>
  <h2 class="sec">Card roster</h2><div class="panel"><table><tr><th>Card</th><th>Camera</th><th>Operator</th><th>Identity evidence stored</th></tr>${det.cards.map((c) => `<tr><td>${esc(c.card_label)}</td><td>${esc(c.camera || '')}</td><td>${esc(c.operator || '')}</td><td>${[c.volume_uuid && 'volume UUID', c.serial && 'serial', c.id_token && 'ID file', c.volume_name && 'name ' + c.volume_name].filter(Boolean).join(', ')}</td></tr>`).join('')}</table><div class="muted">Cards also register themselves when their files clearly name one of the cameras above, or from the action card (Choose camera).</div></div>` : ''}
  ${gear.assets_url ? `<h2 class="sec">Gear</h2><div class="panel"><div class="row"><button class="btn" data-a="gearrefresh" ${disabled}>Refresh gear list</button><span class="muted">${gear.gear.length} items saved · last refresh ${esc(gear.last_refresh || 'never')} · ${gear.pending} added on set, waiting to be sent to the gear list</span></div></div>` : ''}${await deletedList()}`;
}
/* Disks page: take drives / cards off the list. Soft remove of INDEX rows only (nothing on a drive is touched); Undo is in-page, never a native dialog. */
S.ix = { show: 'live', kind: '', away: '', sel: new Set() };
async function ixRemove(keys) {
  if (!keys.length) return;
  let r; try { r = await api('/index/forget', { drives: keys }); } catch (e) { return toast(e.message, 6000); }
  S.ix.sel.clear();
  const n = r.removed.length, why = r.refused.length ? ' Not removed: ' + r.refused.map((x) => x.name + ' (' + x.reason + ')').join('; ') + '.' : '';
  if (n) undoMsg((n === 1 ? r.removed[0].name : n + ' drives and cards') + ' removed from the index. Nothing on the drive was touched.' + why, async () => { await api('/index/restore', { drives: r.removed.map((x) => x.key) }); show('disks'); }, 'Restored', 15000);
  else toast(why.trim(), 6000);
  show('disks');
}
const ixKinds = ['card', 'backup drive', 'ignored', 'unknown'];
async function viewDisks() {
  const ix = S.ix, qs = new URLSearchParams({ show: ix.show }); if (ix.kind) qs.set('kind', ix.kind); if (/^\d+$/.test(ix.away)) qs.set('away_days', ix.away);
  const j = await api('/index/drives?' + qs);
  const shown = new Set(j.drives.map((d) => d.key)); ix.sel = new Set([...ix.sel].filter((k) => shown.has(k)));
  const canRm = !S.ro && ix.show !== 'removed';
  const toolbar = `<div class="row ixbar"><label class="f">Show<select id="ix-show"><option value="live"${ix.show === 'live' ? ' selected' : ''}>Active</option><option value="removed"${ix.show === 'removed' ? ' selected' : ''}>Removed</option><option value="all"${ix.show === 'all' ? ' selected' : ''}>All</option></select></label><label class="f">Kind<select id="ix-kind"><option value="">All kinds</option>${ixKinds.map((k) => `<option${ix.kind === k ? ' selected' : ''}>${k}</option>`).join('')}</select></label><label class="f">Not attached for more than<input id="ix-away" type="number" min="0" max="3650" placeholder="days" value="${esc(ix.away)}" size="5"></label>${canRm ? `<button class="btn" data-a="ixselall">Select all shown</button><button class="btn pri" data-a="ixforgetsel" ${ix.sel.size ? '' : 'disabled'}>Remove selected (${ix.sel.size})</button>` : ''}</div>`;
  const px = S.st.dual ? await api('/index/peer-drives').catch(() => ({ drives: [] })) : { drives: [] };
  const peerHtml = px.drives.length ? `<h2 class="sec">On the other Mac (index pulled over the link; names, sizes and dates only)</h2><table><tr><th>Mac</th><th>Drive</th><th>Kind</th><th>Files</th><th>Indexed</th><th>Plugged in there</th></tr>${px.drives.map((d) => `<tr><td>${esc(d.peer || 'slot ' + d.slot)}</td><td>${esc(d.name)}</td><td>${esc(d.kind || '')}</td><td>${(d.files || 0).toLocaleString('en-GB')}</td><td>${esc(d.snap_finished || 'never')}</td><td>${d.attached ? 'yes' : 'no (last seen ' + esc(d.last_seen || '?') + ')'}</td></tr>`).join('')}</table>` : '';
  $('#main').innerHTML = `<div class="row"><input id="iq" aria-label="Search every indexed drive and card" placeholder="Search every indexed drive and card" size="46"></div>${toolbar}<div id="isr"></div><div class="grid">${j.drives.map((d) => `<article class="dc"><h3>${canRm ? `<label class="ixl"><input type="checkbox" class="ixc" data-key="${esc(d.key)}" aria-label="Select ${esc(d.name)}"${ix.sel.has(d.key) ? ' checked' : ''}></label>` : ''}${esc(d.name)}<span class="chip">${esc(d.kind_label || d.kind || '')}</span>${d.attached ? '' : '<span class="chip">not attached' + (d.days_away ? ' · ' + d.days_away + ' d' : '') + '</span>'}${d.removed ? '<span class="chip">removed</span>' : ''}</h3><div class="where">${d.removed ? 'Removed ' + esc(d.removed_at || '') + ' · ' : ''}${d.files.toLocaleString('en-GB')} files indexed${d.last ? ' · last complete index ' + esc(d.last.finished) + ' (+' + d.last.added + ' / -' + d.last.removed + ' / ~' + d.last.changed + ')' : ' · not indexed yet'}</div>${d.running ? `<span class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-label="Indexing ${esc(d.name)}"><i style="width:100%;opacity:.4"></i></span>` : ''}<div class="foot"><span class="grow"></span>${d.removed ? (S.ro ? '' : `<button class="btn pri" data-a="ixrestore" data-key="${esc(d.key)}">Restore</button>`) : `<button class="btn" data-a="browse" data-key="${esc(d.key)}">Browse</button><button class="btn" data-a="snaps" data-key="${esc(d.key)}">History</button><button class="btn pri" data-a="reindex" data-key="${esc(d.key)}" ${d.attached && !S.ro ? '' : 'disabled'}>${d.last ? 'Re-index' : 'Index'}</button>${S.ro ? '' : `<details class="mm"><summary class="btn ghost" aria-label="More actions for ${esc(d.name)}">&hellip;</summary><div class="mm-b"><button class="btn" data-a="ixforget" data-key="${esc(d.key)}">Remove from index</button></div></details>`}`}</div></article>`).join('') || `<div class="muted">${ix.show === 'removed' ? 'Nothing removed.' : ix.kind || ix.away ? 'No drive or card matches these filters.' : 'Drives and cards appear here when plugged in.'}</div>`}</div><div id="ibrowse"></div>${peerHtml}`;
  $('#iq').addEventListener('input', debounce(async () => { const q = $('#iq').value; if (!q) { $('#isr').innerHTML = ''; return; } const [r, pr] = await Promise.all([api('/index/search?q=' + encodeURIComponent(q)), S.st.dual ? api('/index/peer-search?q=' + encodeURIComponent(q)).catch(() => ({ results: [] })) : { results: [] }]); $('#isr').innerHTML = `<table><tr><th>Drive</th><th>Path</th><th>Size</th></tr>${r.results.map((x) => `<tr><td>${esc(x.drive)}</td><td>${esc(x.path)}</td><td>${fb(x.size)}</td></tr>`).join('')}${pr.results.map((x) => `<tr><td>${esc(x.drive)} <span class="chip">${esc(x.peer || 'other Mac')}${x.attached ? '' : ' · not plugged in'}</span></td><td>${esc(x.path)}</td><td>${fb(x.size)}</td></tr>`).join('')}</table>`; }, 250));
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
  $('#main').innerHTML = `<div class="muted small" style="margin-bottom:8px">${a.telegram.configured ? `Telegram: on · ${a.telegram.queued} queued · last sent ${esc(a.telegram.last_ok || 'never')}${a.telegram.last_error ? ' · last error ' + esc(a.telegram.last_error) : ''}` : 'Alerts also appear in macOS Notification Center. Telegram is optional and not set up.'}</div>
  ${act1.length || vir.length ? `<table><tr><th>When</th><th>Card</th><th>Alert</th><th></th></tr>${vir.map(vrow).join('')}${act1.map((x) => row(x, true)).join('')}</table>` : '<div class="panel list-empty">Nothing needs attention.</div>'}
  ${old.length ? `<details class="panel sec2" style="margin-top:12px"><summary>Earlier alerts (${old.length})</summary><table><tr><th>When</th><th>Card</th><th>Alert</th><th></th></tr>${old.map((x) => row(x, false)).join('')}</table></details>` : ''}`;
}
async function viewSystem() {
  const [h, r, au] = await Promise.all([api('/health'), api('/camera-rules'), api('/audit?n=60')]); const s = S.st.settings;
  const tog = (k, l) => `<label class="chk"><input type="checkbox" data-set="${k}" ${s[k] ? 'checked' : ''} ${S.ro ? 'disabled' : ''}> ${l}</label>`;
  const tg = S.st.telegram, fr = S.st.internal.free;
  $('#main').innerHTML = `<div class="panel"><div class="row" style="margin-top:0"><span class="chip ok" id="ver">v${esc(h.version)}</span><span class="chip ${h.watcher ? 'ok' : 'bad'}">watcher ${h.watcher ? 'on' : 'OFF'}</span><span class="chip ${h.ascmhl ? 'ok' : 'bad'}">ascmhl ${h.ascmhl ? 'available' : 'missing'}</span><span class="chip">${h.volumes} volumes seen</span><span class="chip">${S.st.keep_awake ? 'holding the Mac awake' : 'idle'}</span>
    <span class="chip ${fr < 15e9 ? 'warn' : ''}" id="free">internal ${fb(fr)} free</span><span class="chip ${!tg.configured || !tg.queued ? 'ok' : 'warn'}" id="tg">${tg.configured ? 'Telegram on' + (tg.queued ? ' · ' + tg.queued + ' queued' : '') : 'Alerts on this Mac'}</span></div>
  <div class="row" style="flex-direction:column;align-items:flex-start;gap:10px">${tog('source_verify', 'Re-read the card at the end and compare (source verification)')}${tog('mhl_official_check', 'Check each ASC MHL history with the official ascmhl tool')}${tog('ro_remount', 'Remount cards read-only when detected')}${tog('auto_open_day', "Open today's shooting day by itself with the first card")}${tog('keep_awake', 'Keep the Mac awake while a job runs')}${tog('sync_sound', 'Sync sound: match sound files to video clips by themselves (timecode, slate, waveform)')}${tog('remote_actions', 'Allow actions from the phone and other Macs on your Tailscale network (off = read only)')}</div>
  <div class="muted small">Closed lid or sleep: nothing is lost. On wake the server looks at what is plugged in; interrupted jobs resume by themselves, files already written are checked, unfinished ones redone.</div></div>
  <details class="panel sec2"><summary>Audit log: ${au.chain.ok ? 'chain intact · ' + au.chain.lines + ' lines' : '<b>chain BROKEN at line ' + au.chain.broken_at + '</b>'}</summary><table><tr><th>When</th><th>Action</th><th>Detail</th></tr>${au.tail.slice().reverse().map((x) => `<tr><td>${esc(x.t)}</td><td>${esc(x.a)}</td><td class="mono">${esc(JSON.stringify(Object.fromEntries(Object.entries(x).filter(([k]) => !['t', 'a', 'prev', 'h'].includes(k)))))}</td></tr>`).join('')}</table></details>
  <details class="panel sec2"><summary>How a card is matched to a camera (per format)</summary><table><tr><th>Format</th><th>What it looks for</th><th>Yields</th><th>File systems (HFS+?)</th><th>Evidence per claim</th></tr>${r.rules.map((x) => `<tr><td>${esc(x.name)}</td><td>${esc(x.records)}</td><td>${esc(x.yields)}</td><td>${esc(x.fs)}</td><td>${esc(x.verified)}</td></tr>`).join('')}</table></details>`;
}
const debounce = (f, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => f(...a), ms); }; };
/* The rail (8 tabs): Offload, Clips, Dailies, Sync, Drives, Reports, Calculator, Settings. TABOF maps every page to the tab that stays lit. Other scripts register their page in VIEWS (dailies: proxies.js, drives: the Drives branch). */
const VIEWS = { offload: viewOffload, reports: viewReports, setup: viewSetup, disks: viewDisks, drives: viewDisks, alerts: viewAlerts, system: viewSystem };
const TABOF = { offload: 'offload', live: 'offload', library: 'library', dailies: 'dailies', sync: 'sync', lanes: 'sync', match: 'sync', drives: 'drives', disks: 'drives', reports: 'reports', calc: 'calc', settings: 'settings', more: 'settings', setup: 'settings', alerts: 'settings', group: 'settings', agents: 'settings', system: 'settings', ready: 'settings' };
function pageHead(v) {
  const h = $('#phead'), t = subTab(v);
  if (t) h.innerHTML = `<div class="pgh" style="margin:0"><div class="subnav" role="group" aria-label="${t === 'settings' ? 'Settings pages' : 'Sync pages'}">${SUBS[t].map((p) => `<button type="button" data-go="${p}" ${v === p ? 'aria-current="page"' : ''}>${SUBLABEL[p]}</button>`).join('')}</div></div>`;
  else h.innerHTML = '';
}
let navId = 0;
async function show(v) {
  if (v === 'more') v = 'settings';
  if (SUBS[v]) v = subLast(v);                                                                  /* "settings" / "sync" = the page this viewer used last */
  if (!VIEWS[v]) v = 'offload';
  { const t = subTab(v); if (t) { try { localStorage.setItem('dit-sub-' + t, v); } catch (e) {} } }
  const my = ++navId; S.view = v; save(); closeStatus();
  $$('.tab').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.v === TABOF[v]))); pageHead(v);
  document.body.dataset.view = v; document.body.dataset.tab = TABOF[v] || ''; document.dispatchEvent(new CustomEvent('dit-view', { detail: { view: v, tab: TABOF[v] } }));      /* shell.js: phone More button, collapsible groups; CSS hooks */
  const m = $('#main'); let done = false;
  const sk = setTimeout(() => { if (!done && my === navId) m.innerHTML = '<span class="skel"></span><span class="skel"></span><span class="skel"></span>'; }, 180);
  try { await VIEWS[v](); }
  catch (e) { if (my === navId) m.innerHTML = `<div class="note bad"><b>This page did not load.</b> <span class="muted">${esc(e.message)}</span> <button class="btn" data-a="retryview">Try again</button></div>`; }
  finally { done = true; clearTimeout(sk); }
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
new MutationObserver(debounce(stackify, 60)).observe(document.body, { childList: true, subtree: true });

/* ---------- connection and header ---------- */
function renderConn() {
  const c = $('#conn');
  if (!S.down) { c.hidden = true; return; }
  const s = S.okAt ? Math.max(0, Math.round((Date.now() - S.okAt) / 1000)) : null;
  c.hidden = false; c.innerHTML = `<span class="ctext"><b>Lost connection.</b>${s == null ? '' : ' Last update ' + (s < 5 ? 'just now' : s + ' s ago') + '.'} Retrying.</span>`;
  if (window.__banner) window.__banner();
}
function setDown(d) { if (S.down === d) return; S.down = d; document.body.classList.toggle('offline', d); renderConn(); }
setInterval(() => { if (S.down) renderConn(); }, 1000);
function openStatus(o) { const p = $('#stp'), b = $('#stat'); p.hidden = !o; b.setAttribute('aria-expanded', String(!!o)); }
function closeStatus() { openStatus(false); }
/* theme: Dark / Light / System is theme.js (the header menu, loaded in <head> so the theme is set before first paint) */

/* ---------- polling ---------- */
let stateTag = '';
async function fetchState() {
  /* an unchanged screen answers 304 with no body: nothing is downloaded, parsed or painted (review speed-7) */
  const r = await fetch('/api/state', stateTag && S.st ? { headers: { 'If-None-Match': stateTag } } : {});
  if (r.status === 304 && S.st) return null;
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || r.statusText);
  stateTag = r.headers.get('ETag') || '';
  return j;
}
async function poll() {
  try {
    const st = await fetchState();
    if (st === null) { S.okAt = Date.now(); setDown(false); return; }
    S.st = st; S.ro = !!st.read_only; S.okAt = Date.now(); setDown(false); $('#rob').hidden = !S.ro;
    const dn = st.day ? `D${String(st.day.n).padStart(2, '0')}` : '';
    { const p = $('#proj'), nm = st.project ? st.project.name : '', m = /^(\d{4}-\d{2}-)(.+)$/.exec(nm);   /* a phone hides the year-month prefix (every name starts with it) and keeps the client part */
      if (!st.project) p.textContent = 'No project'; else p.innerHTML = (m ? '<span class="pj-d">' + esc(m[1]) + '</span>' + esc(m[2]) : esc(nm)) + (dn ? ' · ' + esc(dn) : '');
      p.title = st.project ? nm + (dn ? ' · ' + dn : '') + '. Opens Setup.' : 'Project and shooting day. Opens Setup.'; }
    $('#proj').className = 'chip ' + (st.project ? '' : 'warn'); $('#dayc').textContent = st.day ? `${dn} · ${st.day.date}` : 'no shooting day yet';
    const set = (id, t, c) => { const e = $(id); if (e) { e.textContent = t; if (c != null) e.className = 'chip ' + c; } };
    set('#ver', 'v' + st.version); set('#tg', st.telegram.configured ? `Telegram on${st.telegram.queued ? ' · ' + st.telegram.queued + ' queued' : ''}` : 'Alerts on this Mac', !st.telegram.configured || !st.telegram.queued ? 'ok' : 'warn');
    set('#free', `internal ${fb(st.internal.free)} free`, st.internal.free < 15e9 ? 'warn' : '');
    if (S.view === 'offload') { if (!$('#grid')) await viewOffload(); else { patchCards(st.cards); recent(st); banner(st); } }
  } catch (e) { setDown(true); }
}
let timer; const loop = () => { poll(); timer = setTimeout(loop, document.hidden ? 30000 : 1500); };   /* a hidden tab barely polls; coming back polls at once */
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
      const keys = items.map((n) => n.dataset.key); const k = keys.splice(from, 1)[0]; keys.splice(to, 0, k); S.order = keys.concat(S.order.filter((x) => !keys.includes(x))); save(); S.dragging = false; patchCards(S.st.cards);
    };
    document.addEventListener('pointermove', move, true); document.addEventListener('pointerup', up, true);
  });
  document.addEventListener('keydown', (e) => {
    const g = e.target.closest && e.target.closest('[data-grip]'); if (!g || !['ArrowUp', 'ArrowDown'].includes(e.key)) return; e.preventDefault();
    const key = g.closest('.dc').dataset.key, i = S.order.indexOf(key), j = i + (e.key === 'ArrowUp' ? -1 : 1); if (i < 0 || j < 0 || j >= S.order.length) return;
    [S.order[i], S.order[j]] = [S.order[j], S.order[i]]; save(); patchCards(S.st.cards); const y = window.scrollY; const nb = $(`.dc[data-key="${CSS.escape(key)}"] [data-grip]`); if (nb) nb.focus({ preventScroll: true }); window.scrollTo(0, y);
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
      ? `<p>These are versions that the other Mac replaced with a newer save. Nothing is lost. This list is read only: to bring a value back, type it into the project again.</p><table><tr><th>Replaced</th><th>Saved on the Mac</th><th>Name</th><th>Client</th><th>GB per day</th><th>Notes</th></tr>${j.versions.map((v) => `<tr><td>${esc(when(v.kept_at))}</td><td>${esc(v.wslot == null ? '' : 'Mac ' + v.wslot)}</td><td>${esc(v.row.name || '')}</td><td>${esc(v.row.client || '')}</td><td>${esc(v.row.daily_gb == null ? '' : v.row.daily_gb)}</td><td>${esc(v.row.descr || v.row.notes || '')}</td></tr>`).join('')}</table>`
      : 'No earlier versions: nothing of this project was replaced by the other Mac.';
  } catch (err) { host.textContent = 'Could not load earlier versions: ' + err.message; }
}, true);
document.addEventListener('toggle', (e) => { const t = e.target; if (t.matches && t.matches('details[data-det]')) { t.open ? S.det.add(t.dataset.det) : S.det.delete(t.dataset.det); save(); } }, true);
document.addEventListener('change', (e) => { if (e.target.id === 'cm-g') { const o = e.target.selectedOptions[0], s = $('#cm-s'); if (o && s && o.dataset.serial) s.value = o.dataset.serial; } });
document.addEventListener('change', (e) => {                                          /* Disks page: filters and the per-card tick boxes */
  const t = e.target; if (!t || !t.id && !(t.classList && t.classList.contains('ixc'))) return;
  if (t.classList.contains('ixc')) { t.checked ? S.ix.sel.add(t.dataset.key) : S.ix.sel.delete(t.dataset.key); return ixSyncSel(); }   /* in place: no refetch, focus stays on the box */
  /* a filter redraws the page; the control the person changed gets its focus back (only if it had it) */
  const had = document.activeElement === t, back = async () => { await show('disks'); if (had) { const n = document.getElementById(t.id); if (n) n.focus({ preventScroll: true }); } };
  if (t.id === 'ix-show') { S.ix.show = t.value; S.ix.sel.clear(); return back(); }
  if (t.id === 'ix-kind') { S.ix.kind = t.value; return back(); }
  if (t.id === 'ix-away') { S.ix.away = t.value.trim(); return back(); }
});
/* Disks: keep the tick boxes, the Remove selected button and its count in step without redrawing the page */
function ixSyncSel() {
  const n = S.ix.sel.size, b = document.querySelector('[data-a="ixforgetsel"]'); if (!b) return;
  b.disabled = !n; b.textContent = 'Remove selected (' + n + ')';
}
/* the "..." menus: one open at a time; Escape or a click anywhere else closes them (Escape returns focus to the button) */
document.addEventListener('toggle', (e) => { const t = e.target; if (t.matches && t.matches('details.mm') && t.open) $$('details.mm[open]').forEach((o) => { if (o !== t) o.open = false; }); }, true);
document.addEventListener('click', (e) => { $$('details.mm[open]').forEach((o) => { if (!o.contains(e.target)) o.open = false; }); });
document.addEventListener('keydown', (e) => { if (e.key !== 'Escape') return; const o = document.querySelector('details.mm[open]'); if (!o) return; o.open = false; const s = o.querySelector('summary'); if (s) s.focus(); e.stopPropagation(); }, true);
document.addEventListener('change', async (e) => { const k = e.target.dataset && e.target.dataset.set; if (k) { await act('/settings', { [k]: e.target.checked }, 'Saved'); } });
document.addEventListener('click', async (e) => {
  const b = e.target.closest('button'); if (!b) return; const a = b.dataset.a, id = b.dataset.id;
  if (b.id === 'proj') return show('setup');
  if (b.id === 'theme' || b.dataset.themeSet) return;
  if (b.id === 'stat' || b.id === 'cbmore') { return openStatus($('#stp').hidden); }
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
    case 'cancelform': S.form = null; S.sig.clear(); return patchCards(S.st.cards);
    case 'doresolve': { const r = await act(`/job/${id}/resolve`, { camera_id: +v('#rf-cam'), card_label: v('#rf-card'), operator: v('#rf-op'), write_id_file: $('#rf-id').checked }, 'Filed'); if (r) { S.form = null; S.sig.clear(); } return; }
    case 'rfaddcam': {
      const nm = (v('#rf-new') || '').trim(); if (!nm) { toast('Type a camera name first, for example Cam A', 3500); return; }
      const p = S.st.project; if (!p) { toast('Pick a project in Setup first', 3500); return; }
      const r = await act('/camera', { project_id: p.id, label: nm, gear_uid: null, brand: '', model: (v('#rf-newm') || '').trim(), body_serial: '', operator: '', formats: '', model_id: null, lenses: [] }, 'Camera added');
      if (r) { S.proj = await api('/project/' + p.id); S.sig.clear(); patchCards(S.st.cards); const f = $('#rf-cam'); if (f) f.focus(); }
      return;
    }
    case 'assigntile': { const r = await act('/drive/assign', { drive_id: +id, project_id: S.st.project.id, role: b.dataset.role }, 'Assigned as Copy ' + b.dataset.role); if (r) { S.sig.clear(); patchCards(S.st.cards); } return; }
    case 'ejectask': S.ejectAsk = b.dataset.key; S.sig.clear(); patchCards(S.st.cards); { const g = $('[data-a="ejectgo"]'); if (g) g.focus(); } return;
    case 'ejectno': S.ejectAsk = null; S.sig.clear(); return patchCards(S.st.cards);
    case 'ejectgo': { S.ejectAsk = null; const r = await act('/volume/eject', { mount: b.dataset.mount }, b.dataset.name + ' ejected. You can pull it out.'); S.sig.clear(); if (S.st) patchCards(S.st.cards); return r; }
    case 'prepare': return act('/drive/prepare', { mount: b.dataset.mount }, 'Drive prepared');
    case 'markcard': return act('/volume/mark-card', { mount: b.dataset.mount }, 'Treating it as a card');
    case 'dismiss': { for (const one of String(id).split(',')) { try { await api(`/alert/${one}/dismiss`, {}); } catch (e) { toast(e.message, 5000); } } return poll(); }
    case 'dismissa': { await act(`/alert/${id}/dismiss`, {}, 'Dismissed'); return show('alerts'); }
    case 'retryview': return show(S.view);
    case 'linkdetails': { openStatus(true); const st = $('#stat'); if (st) st.focus(); return; }                  /* the link alert's Details: the same panel the header icon opens */
    case 'makereport': return window.DITExport && window.DITExport.make().catch((e) => toast(e.message, 5000));
    case 'joblog': DITLinks.openPage('/api/job/' + id + '/log'); return;   /* REPORT-LINKS */
    case 'jobreport': { const j = await api('/reports'); const r = j.reports.filter((x) => x.ref === 'job' + id && x.fmt === 'html').sort((p, q) => q.rev - p.rev)[0]; if (r) DITLinks.openReport(r.id, 'html', r.name); else toast('No report yet');   /* REPORT-LINKS */ return; }
    case 'activate': await act('/project/active', { id: +id }, 'Active'); return show('setup');
    case 'newproject': { const r = await act('/project', { name: v('#np'), client: v('#npc'), daily_gb: +v('#npg') }, 'Project created'); if (r) show('setup'); return; }
    case 'addday': { await act('/day', { project_id: S.st.project.id }, 'Day added'); return show('setup'); }
    case 'assign': { await act('/drive/assign', { drive_id: +v('#as-d'), project_id: S.st.project.id, role: v('#as-r') }, 'Assigned'); return show('setup'); }
    case 'addcam': { const g = v('#cm-g'); await act('/camera', { project_id: S.st.project.id, label: v('#cm-l'), gear_uid: g || null, brand: v('#cm-b'), model: v('#cm-m'), body_serial: v('#cm-s'), operator: v('#cm-o'), formats: v('#cm-f'), model_id: v('#cm-mod') || null, lenses: v('#cm-lens') ? [v('#cm-lens')] : [] }, 'Camera added'); return show('setup'); }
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
    case 'reverifyday': { $('#rvres').textContent = 'Reading every verified file again on every connected copy...'; const r = await act('/reverify', { day_id: +id }); $('#rvres').textContent = r ? `Checked ${r.checked} files: ${r.bad.length ? r.bad.length + ' problem(s): ' + r.bad.slice(0, 3).join('; ') : 'all match the recorded checksums'}${r.missing.length ? ' · ' + r.missing.join('; ') : ''}` : ''; return; }
    case 'ixforget': return ixRemove([b.dataset.key]);
    case 'ixforgetsel': return ixRemove([...S.ix.sel]);
    case 'ixselall': $$('.ixc').forEach((c) => { S.ix.sel.add(c.dataset.key); c.checked = true; }); return ixSyncSel();
    case 'ixrestore': { try { await api('/index/restore', { drives: [b.dataset.key] }); toast('Restored'); } catch (e) { toast(e.message, 5000); } return show('disks'); }
    case 'reindex': await act('/index/reindex', { drive: b.dataset.key }, 'Re-indexing'); return setTimeout(() => show('disks'), 1500);
    case 'browse': { const j = await api('/index/browse?drive=' + encodeURIComponent(b.dataset.key) + '&path=' + encodeURIComponent(b.dataset.path || '')); $('#ibrowse').innerHTML = `<h2 class="sec">${esc(j.path || '/')}</h2><table>${j.folders.map((f) => `<tr><td><button class="btn ghost" data-a="browse" data-key="${esc(b.dataset.key)}" data-path="${esc((j.path ? j.path + '/' : '') + f.name)}">${esc(f.name)}/</button></td><td>${f.files} files</td><td>${fb(f.bytes)}</td></tr>`).join('')}${j.files.map((f) => `<tr><td>${esc(f.name)}</td><td></td><td>${fb(f.size)}</td></tr>`).join('')}</table>`; return; }
    case 'snaps': { const j = await api('/index/snapshots?drive=' + encodeURIComponent(b.dataset.key)); $('#ibrowse').innerHTML = `<h2 class="sec">Index history</h2><table><tr><th>Finished</th><th>Result</th><th>Files</th><th>Added</th><th>Removed</th><th>Changed</th><th>Moved</th><th>Renamed</th></tr>${j.snapshots.map((s) => `<tr><td>${esc(s.finished)}</td><td>${esc(s.state)}${s.complete ? '' : ' (old index kept)'}</td><td>${s.files}</td><td>${s.added ?? ''}</td><td>${s.removed ?? ''}</td><td>${s.changed ?? ''}</td><td>${s.moved ?? ''}</td><td>${s.renamed ?? ''}</td></tr>`).join('')}</table>`; return; }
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
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#stp').hidden) { closeStatus(); $('#stat').focus(); } });
