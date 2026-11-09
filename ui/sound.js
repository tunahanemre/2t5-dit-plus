'use strict';
/* Sound-sync screens (spec: agent-hub/specs/2026-11-08-dit-sync-sound-pass-spec.md section 9), on the real routes of this branch:
   GET/POST /api/names, GET /api/mc/groups, POST /api/mc/(regroup|split|nudge|rename|release), GET /api/sync/health, POST /api/settings (timecode_mode).
   Names panel "Cameras and sound" (Setup): a settings row per channel, saved on Enter or when you leave the field, a message strip with Undo that never moves anything.
   Sync lanes (Reports > Sync lanes): a ruler, one row per camera angle, one per recorder lane, the Not placed strip. Color means state and every state also has a word.
   NO JUMPS: every block, button and row has the same box in every state (a selected one changes color only); changing text sits in a reserved slot.
   Classic script, after app.js / kit.js / safety.js. Uses $, $$, esc, api, S, KIT, toast, show. No native dialog. */
(() => {
  const RATE = 48000;
  async function post(path, body) {
    const r = await fetch('/api' + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    let j = {}; try { j = await r.json(); } catch (e) {}
    return { ok: r.ok && j.ok !== false, status: r.status, j };
  }
  const SC = { ixml: "mixer's name", default: 'default', recorder: 'set for the recorder', roll: 'set for this roll', file: 'set for this file' };

  /* ================= names panel ================= */
  async function namesPanel() {
    const cur = S.st && S.st.project; if (!cur) return;
    let d = await api('/names?project_id=' + cur.id);
    const host = document.createElement('div'); host.id = 'sn-host';
    host.innerHTML = `<h2 class="sec">Cameras and sound: names</h2><div class="panel" id="sn-panel"><p class="muted small" style="margin-top:0">These names show on the proxies, the exports and the reports. The sound files keep the recorder's own names. Press Enter or leave the field to save.</p>
      <div class="sn-strip" role="status" aria-live="polite"><span data-sn-msg></span><button type="button" class="btn ghost" data-sn-undo hidden>Undo</button></div><div class="sn-stale" data-sn-stale role="status" aria-live="polite"></div><div data-sn-body></div></div>`;
    $('#main').appendChild(host);
    const msg = (t, undo) => { $('[data-sn-msg]', host).textContent = t || ''; const u = $('[data-sn-undo]', host); u.hidden = !undo; host._undo = undo || null; };
    const pick = {};                                    /* recorder key -> chosen target ("rec", "roll:<n>", "file:<n>") */
    const targetOf = (rec) => {
      const t = pick[rec.key] || (rec.known_unit ? 'rec' : (rec.rolls[0] ? 'roll:0' : 'rec'));
      const fch = (((rec.rolls[0] || {}).files || [])[0] || {}).channels || [];
      if (t === 'rec') return { scope: 'recorder', ref: rec.key, channels: rec.channels.map((c) => ({ ...c, on: c.on !== undefined ? c.on : (fch.find((x) => x.ch === c.ch) || {}).on })), label: 'all files of this recorder in this project' };
      const [k, i] = t.split(':'); const roll = rec.rolls[+i] || rec.rolls[0];
      if (k === 'roll') return { scope: 'roll', ref: String(roll.job_id), channels: (roll.files[0] || {}).channels || [], label: 'every file of roll ' + roll.card };
      const files = rec.rolls.flatMap((r) => r.files), f = files[+i] || files[0];
      return { scope: 'file', ref: f.ref, channels: f.channels || [], label: 'this one file' };
    };
    function chRow(rec, tg, c) {
      const conf = (d.conflicts || []).filter((x) => x.scope === tg.scope && String(x.ch) === String(c.ch) && x.field === 'name');
      return `<div class="sn-row" data-ch="${c.ch}"><span class="sn-l">Channel ${c.ch}</span><span class="sn-d" title="The name in the file">${esc(c.default)}</span>
        <div class="sn-f"><input data-sn-in data-rk="${esc(rec.key)}" data-ch="${c.ch}" value="${esc(c.name)}" maxlength="32" aria-label="Your name for channel ${c.ch} (${esc(c.default)})" ${S.ro ? 'disabled' : ''}><span class="sn-e" role="alert"></span>
          <span class="sn-h small muted">${esc(SC[c.scope] || '')}${c.mixer_wrote ? ` · the mixer wrote "${esc(c.mixer_wrote)}" here` : ''}${c.conflict || conf.length ? ' · Two edits: pick one ' + conf.flatMap((x) => x.rows).map((r) => `<button type="button" class="btn ghost sn-pick" data-sn-use="${esc(r.name)}">${esc(r.name || '(default)')}${r.who ? ' (' + esc(r.who) + ')' : ''}</button>`).join('') : ''}</span></div>
        <button type="button" class="btn sn-on" data-sn-on="${c.ch}" aria-pressed="${!!c.on}" aria-label="Channel ${c.ch} on in exports" ${S.ro ? 'disabled' : ''} title="Whether this channel is switched on in the exports">${c.on ? 'On in exports' : 'Off in exports'}</button></div>`;
    }
    /* A repaint replaces every row, so the field the person is in is found again afterwards by what it is (recorder or angle, channel), focus, the text typed so far
       and the caret are put back. Without this a save sent a keyboard user back to the top of the page and cost a click into the next field its focus. */
    const at = (n, v) => (v == null || v === '' ? '' : `[${n}="${CSS.escape(String(v))}"]`);
    function focusKey() {
      const ae = document.activeElement, body = $('[data-sn-body]', host); if (!ae || !body.contains(ae)) return null;
      const D = ae.dataset, rec = ae.closest('.sn-rec'); let sel = null;
      if (ae.matches('[data-sn-in]')) sel = '[data-sn-in]' + at('data-rk', D.rk) + at('data-scope', D.scope) + at('data-ref', D.ref) + at('data-ch', D.ch);
      else if (ae.matches('[data-sn-on]')) sel = '[data-sn-on]' + at('data-sn-on', D.snOn);
      else if (ae.matches('[data-sn-scope]')) sel = '[data-sn-scope]' + at('data-sn-scope', D.snScope);
      if (!sel || !rec) return null;
      const isIn = ae.matches('input');
      return { ri: [...body.querySelectorAll('.sn-rec')].indexOf(rec), sel, v: isIn ? ae.value : null, a: isIn ? ae.selectionStart : null, b: isIn ? ae.selectionEnd : null, was: isIn ? ae.defaultValue : null };
    }
    function restoreFocus(k) {
      if (!k) return; const rec = $$('.sn-rec', $('[data-sn-body]', host))[k.ri]; if (!rec) return;
      const n = rec.querySelector(k.sel); if (!n) return;
      if (k.v != null && n.value !== k.v && k.v !== k.was) { n.value = k.v; }                 /* the text typed after the save started stays; an unchanged field takes the saved value */
      n.focus({ preventScroll: true });
      if (k.v != null && n.value === k.v) { try { n.setSelectionRange(k.a, k.b); } catch (e) {} }
    }
    function paint() {
      const fk = focusKey();
      paintBody();
      restoreFocus(fk);
    }
    function paintBody() {
      const exs = d.export_stale && d.export_stale.count;
      const rec = (d.recorders || []).map((r) => {
        const tg = targetOf(r), files = r.rolls.flatMap((x) => x.files);
        const opts = (r.known_unit ? [['rec', 'Whole recorder (all files)']] : []).concat(r.rolls.map((x, i) => ['roll:' + i, 'Roll ' + x.card])).concat(files.map((f, i) => ['file:' + i, 'File ' + f.name]));
        const cur2 = pick[r.key] || (r.known_unit ? 'rec' : 'roll:0');
        return `<div class="sn-rec"><h3>${esc(r.label || r.label_default)} ${r.known_unit ? '' : '<span class="chip">no serial: roll or file only</span>'}</h3><div class="row"><label class="f">Applies to<select data-sn-scope="${esc(r.key)}">${opts.map(([v, l]) => `<option value="${esc(v)}" ${v === cur2 ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></label><span class="muted small">${esc(tg.label)}</span></div>${tg.channels.map((c) => chRow(r, tg, c)).join('') || '<p class="muted small">No channels read from this recorder yet.</p>'}</div>`;
      }).join('');
      const ang = (d.angles || []).map((a) => `<div class="sn-row sn-two"><span class="sn-l">Camera</span><span class="sn-d">${esc(a.default)}</span><div class="sn-f"><input data-sn-in data-scope="angle" data-ref="${esc(a.ref)}" value="${esc(a.name)}" maxlength="32" aria-label="Angle name for ${esc(a.default)}" ${S.ro ? 'disabled' : ''}><span class="sn-e" role="alert"></span></div></div>`).join('');
      const cam = (d.camaudio || []).map((a) => `<div class="sn-row sn-two"><span class="sn-l">${esc(a.camera)} audio ${a.ch}</span><span class="sn-d">${esc(a.default)}</span><div class="sn-f"><input data-sn-in data-scope="camaudio" data-ref="${esc(a.ref)}" data-ch="${a.ch}" value="${esc(a.name)}" maxlength="32" aria-label="Name of camera audio channel ${a.ch}"><span class="sn-e" role="alert"></span></div></div>`).join('');
      const sl = $('[data-sn-stale]', host); sl.textContent = exs ? `Names changed after your last export (${exs}). Export again so the editors get them.` : ''; if (exs) sl.dataset.on = '1'; else delete sl.dataset.on;
      $('[data-sn-body]', host).innerHTML = `${rec || '<p class="muted">No sound recorder has been offloaded in this project yet.</p>'}
        <div class="sn-rec"><h3>Camera angles</h3>${ang || '<p class="muted small">No camera yet.</p>'}</div>${cam ? `<div class="sn-rec"><h3>Camera sound</h3>${cam}</div>` : ''}`;
    }
    async function save(inp, name, extra) {
      const rk = inp.dataset.rk; let body;
      if (rk) { const r = (d.recorders || []).find((x) => x.key === rk), tg = targetOf(r); body = { project_id: cur.id, scope: tg.scope, ref: tg.ref, ch: +inp.dataset.ch, name }; }
      else body = { project_id: cur.id, scope: inp.dataset.scope, ref: inp.dataset.ref, ch: inp.dataset.ch ? +inp.dataset.ch : 0, name };
      Object.assign(body, extra || {});
      const err = inp.parentNode.querySelector('.sn-e');
      const r = await post('/names', body);
      if (!r.ok) {
        err.textContent = r.j.error || 'Could not save.'; inp.dataset.bad = '1';
        const sw = rk && r.status === 422 && (targetOf((d.recorders || []).find((x) => x.key === rk)).channels || []).find((c) => c.ch !== +inp.dataset.ch && c.name.toLowerCase() === name.toLowerCase());
        if (sw) err.insertAdjacentHTML('beforeend', ` <button type="button" class="btn ghost sn-pick" data-sn-swap="${sw.ch}" data-ch="${inp.dataset.ch}">Swap with ${esc(sw.name)}</button>`);
        return;
      }
      err.textContent = ''; delete inp.dataset.bad;
      const prev = r.j.previous, eff = r.j.effective || {};
      msg(`${eff.name || name || 'Default'} saved${r.j.overridden_by ? ` (overridden here by ${r.j.overridden_by.scope}: ${r.j.overridden_by.name})` : ''}.`, async () => {
        const pn = prev && typeof prev === 'object' ? (prev.scope === body.scope ? prev.name : '') : (typeof prev === 'string' ? prev : '');
        await post('/names', { ...body, name: pn || '' }); d = await api('/names?project_id=' + cur.id); paint(); msg('Undone.');
      });
      d = await api('/names?project_id=' + cur.id); paint();
    }
    host.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.matches('[data-sn-in]')) { e.preventDefault(); e.target.blur(); } if (e.key === 'Escape' && e.target.matches('[data-sn-in]')) { e.target.value = e.target.defaultValue; e.target.parentNode.querySelector('.sn-e').textContent = ''; } });
    host.addEventListener('focusout', (e) => { const i = e.target; if (!i.matches || !i.matches('[data-sn-in]') || S.ro) return; if (i.value.trim() === i.defaultValue.trim()) return; save(i, i.value.trim()); });
    host.addEventListener('change', (e) => { const s = e.target.closest('[data-sn-scope]'); if (s) { pick[s.dataset.snScope] = s.value; paint(); const n = $(`[data-sn-scope="${CSS.escape(s.dataset.snScope)}"]`, host); if (n) n.focus(); } });
    host.addEventListener('click', async (e) => {
      if (e.target.closest('[data-sn-undo]')) { const u = host._undo; msg(''); if (u) await u(); return; }
      const on = e.target.closest('[data-sn-on]'); if (on) {
        const sec = on.closest('.sn-rec'), rk = $('[data-rk]', sec).dataset.rk, r = d.recorders.find((x) => x.key === rk), tg = targetOf(r), ch = +on.dataset.snOn, c = tg.channels.find((x) => x.ch === ch), nv = !(c && c.on);
        const res = await post('/names', { project_id: cur.id, scope: tg.scope, ref: tg.ref, ch, on: nv });
        if (!res.ok) return msg(res.j.error || 'Could not save.'); d = await api('/names?project_id=' + cur.id); paint(); msg(`Channel ${ch} is now ${nv ? 'on' : 'off'} in exports.`);
        const nb = $(`[data-sn-on="${ch}"]`, $(`[data-rk="${CSS.escape(rk)}"]`, host).closest('.sn-rec')); if (nb) nb.focus(); return;
      }
      const use = e.target.closest('[data-sn-use]'); if (use) { const i = $('[data-sn-in]', use.closest('.sn-row')); await save(i, use.dataset.snUse); return; }
      const sw = e.target.closest('[data-sn-swap]'); if (sw) { const i = $(`[data-sn-in][data-ch="${sw.dataset.ch}"]`, sw.closest('.sn-rec')); await save(i, i.value.trim(), { swap_with: +sw.dataset.snSwap }); }
    });
    paint();
  }

  /* ================= Setup: how the shoot handles timecode (Production Info) ================= */
  async function tcPanel() {
    const s = (S.st && S.st.settings) || {}; if (!('timecode_mode' in s)) return;
    const host = document.createElement('div'); host.id = 'sn-tc';
    host.innerHTML = `<h2 class="sec">Timecode on this shoot (information only)</h2><div class="panel"><div class="row"><label class="f">How the cameras and recorders were set<select id="sn-tcm">${[['jammed', 'Jammed to the same clock all day'], ['record-run', 'Record run'], ['hour-per-roll', 'One hour per roll'], ['none', 'No timecode']].map(([v, l]) => `<option value="${v}" ${s.timecode_mode === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div><p class="muted small" style="margin:0;min-height:2.7em" data-tcm role="status" aria-live="polite">The sync health check judges drift and a lost jam only against this choice.</p></div>`;
    $('#main').appendChild(host);
    $('#sn-tcm', host).addEventListener('change', async (e) => { const r = await post('/settings', { timecode_mode: e.target.value }); $('[data-tcm]', host).textContent = r.ok ? 'Saved.' : (r.j.error || 'Could not save.'); });
  }

  /* ================= Sync lanes ================= */
  const L = { day: null, sel: null, d: null, h: null };
  const fmtS = (s) => { s = Math.max(0, +s || 0); const m = Math.floor(s / 60); return m + ':' + String(Math.floor(s % 60)).padStart(2, '0'); };
  const stOf = (a) => (a.locked ? 'Locked' : a.drift_flag ? 'Drift' : a.confidence < 0.5 ? 'Candidate' : 'Placed');
  const lvOf = (a) => (a.drift_flag || a.confidence < 0.5 ? 'warn' : '');
  async function viewLanes() {
    const cur = S.st && S.st.project, m = $('#main');
    if (!cur) { m.innerHTML = '<div class="panel">Pick a project in Setup first.</div>'; return; }
    const det = await api('/project/' + cur.id), days = det.days || [];
    if (!L.day || !days.some((x) => x.id === L.day)) L.day = days.length ? days[0].id : null;
    m.innerHTML = `<div class="pgh"><h1 style="margin:0;font-size:var(--t4)">Sync lanes</h1></div>
      <div class="row"><label class="f">Shooting day<select id="sl-day">${days.map((x) => `<option value="${x.id}" ${x.id === L.day ? 'selected' : ''}>D${String(x.n).padStart(2, '0')} ${esc(x.date)}</option>`).join('') || '<option value="">none yet</option>'}</select></label><button type="button" class="btn" id="sl-report" ${L.day ? '' : 'disabled'}>Sound report for the day</button></div>
      <div class="sl-health" id="sl-health" aria-label="Timecode health"></div>
      <div class="sl-ctl panel" id="sl-ctl" role="group" aria-label="Move the selected block"><span class="sl-lbl mono" id="sl-lbl" role="status" aria-live="polite">Select a camera first to move it.</span><span class="sl-btns"><button type="button" class="btn" data-nu="-10" disabled>&minus;10 frames</button><button type="button" class="btn" data-nu="-1" disabled>&minus;1 frame</button><button type="button" class="btn" data-nu="1" disabled>+1 frame</button><button type="button" class="btn" data-nu="10" disabled>+10 frames</button><button type="button" class="btn" id="sl-split" disabled>Split out</button><button type="button" class="btn" id="sl-rel" disabled>Back to automatic</button></span></div>
      <div id="sl-groups"></div><h2 class="sec">Not placed</h2><div class="sl-np panel" id="sl-np"></div><div class="sl-msg" id="sl-msg" role="status" aria-live="polite"></div>`;
    $('#sl-day').addEventListener('change', (e) => { L.day = +e.target.value; L.sel = null; load(); });
    $('#sl-report').addEventListener('click', () => { if (window.DITLinks && L.day) DITLinks.openPage('/api/sync/report?day_id=' + L.day + '&fmt=html'); });
    m.onclick = onClick; m.onkeydown = (e) => { if (e.key === 'Enter' && e.target.matches('[data-gname]')) { e.preventDefault(); e.target.blur(); } };
    m.removeEventListener('focusout', onFocusOut); m.addEventListener('focusout', onFocusOut);                  /* there is no onfocusout property in the browser: a listener */
    await load();
  }
  const say = (t) => { const e = $('#sl-msg'); if (e) e.textContent = t || ''; };
  async function load() {
    const cur = S.st.project; if (!L.day) { L.d = { groups: [], not_placed: [] }; paint(); return; }
    const [g, h] = await Promise.all([api(`/mc/groups?project_id=${cur.id}&day_id=${L.day}`), api(`/sync/health?day_id=${L.day}&project_id=${cur.id}`).catch(() => null)]);
    L.d = g; L.h = h; paint();
  }
  function findSel() { if (!L.sel || !L.d) return null; const g = L.d.groups.find((x) => x.gid === L.sel.gid); const a = g && g.angles.find((x) => x.vjob === L.sel.vjob && x.vrel === L.sel.vrel); return a ? { g, a } : null; }
  function ticks(span) { const step = span <= 20 ? 5 : span <= 60 ? 10 : span <= 300 ? 30 : 60, out = []; for (let t = 0; t <= span; t += step) out.push(t); return out; }
  /* the lanes are rebuilt on every load: the field or block the person is on is found again afterwards, with the typed text and the caret */
  const qa = (n, v) => `[${n}="${CSS.escape(String(v))}"]`;
  function lanesKey() {
    const ae = document.activeElement; if (!ae || !ae.matches) return null; const D = ae.dataset;
    if (ae.matches('[data-gname]') && $('#sl-groups').contains(ae)) return { s: '#sl-groups [data-gname]' + qa('data-gid', D.gid), v: ae.value, was: ae.defaultValue, a: ae.selectionStart, b: ae.selectionEnd };
    if (ae.matches('[data-blk]') && $('#sl-groups').contains(ae)) return { s: '#sl-groups [data-blk]' + qa('data-gid', D.gid) + qa('data-vjob', D.vjob) + qa('data-vrel', D.vrel), vis: true };
    if (ae.matches('[data-np]') && $('#sl-np').contains(ae)) return { s: '#sl-np [data-np]' + qa('data-np', D.np) };
    return null;
  }
  function lanesRestore(k) {
    if (!k) return; const n = [...$$(k.s)].find((x) => !k.vis || x.offsetParent !== null) || $(k.s); if (!n) return;
    if (k.v != null && k.v !== k.was) n.value = k.v;
    n.focus({ preventScroll: true }); if (k.v != null) { try { n.setSelectionRange(k.a, k.b); } catch (e) {} }
  }
  function paint() { const k = lanesKey(); paintLanes(); lanesRestore(k); }
  function paintLanes() {
    const d = L.d, h = L.h;
    $('#sl-health').innerHTML = h && h.cameras && h.cameras.length ? h.cameras.map((c) => `<span class="chip ${c.level === 'ok' ? 'ok' : c.level === 'bad' ? 'bad' : 'warn'}" title="${esc(c.recorder || '')} · ${c.pairs} pair${c.pairs === 1 ? '' : 's'} · slope ${c.slope_s_per_h} s/h">${esc(c.camera)}: ${esc(c.verdict)}</span>`).join('') + `<span class="muted small"> Timecode mode: ${esc((h.mode || '').replace('-', ' '))}</span>` : '<span class="muted small">No timecode pairs to judge yet.</span>';
    $('#sl-groups').innerHTML = d.groups.length ? d.groups.map((g) => groupHtml(g)).join('') : '<div class="panel muted">No group yet. Two cameras that filmed the same moment are grouped by themselves when their sound matches.</div>';
    const s = findSel(), lbl = $('#sl-lbl');
    $('#sl-np').innerHTML = d.not_placed.length ? d.not_placed.map((n, i) => `<div class="sl-npi"><span><b class="mono">${esc(n.name)}</b> · ${esc(n.angle)}<span class="muted"> · ${esc(n.reason)}</span></span><button type="button" class="btn" data-np="${i}" ${s && !S.ro ? '' : 'disabled'}>${s ? 'Add to ' + esc(s.g.name) : 'Select a camera first'}</button></div>`).join('') : '<span class="muted">None</span>';
    $$('[data-nu],#sl-split,#sl-rel').forEach((b) => { b.disabled = !s || S.ro; });
    lbl.textContent = s ? `${s.a.angle} · starts ${s.a.start_frames} frames (${(s.a.start_samples / RATE).toFixed(2)} s) · ${stOf(s.a)}` : 'Select a camera first to move it.';
  }
  function groupHtml(g) {
    /* the time axis is the group length rounded UP to a ruler step (plus one second), so moving one camera by a frame never rescales the other blocks */
    const raw = Math.max(1, g.span_s || 1), stp = raw <= 20 ? 5 : raw <= 60 ? 10 : raw <= 300 ? 30 : 60, span = Math.ceil((raw + 1) / stp) * stp, pc = (s) => Math.max(0, Math.min(100, (s / span) * 100));
    const sel = (a) => L.sel && L.sel.gid === g.gid && L.sel.vjob === a.vjob && L.sel.vrel === a.vrel;
    const angle = (a) => { const st = a.start_samples / RATE; return `<div class="sl-row"><span class="sl-name" title="${esc(a.angle)}">${esc(a.angle)}</span><div class="sl-track"><button type="button" class="sl-blk" data-blk data-gid="${esc(g.gid)}" data-vjob="${a.vjob}" data-vrel="${esc(a.vrel)}" aria-pressed="${sel(a)}" data-lv="${lvOf(a)}" style="left:${pc(st)}%;width:${Math.max(3, pc(a.dur_s))}%" title="${esc(a.angle)} · ${esc(stOf(a))} · starts ${a.start_frames} frames · ${esc(a.method)}"><b>${esc(stOf(a))}</b> ${esc(a.name)}</button></div></div>`; };
    const snd = (s) => { const f = s.files[0] || {}, at = Math.max(0, (f.at_samples || 0) / RATE); return `<div class="sl-row snd"><span class="sl-name" title="${esc(s.name)}">${esc(s.files.map((x) => x.name).join(', ') || 'Sound')}</span><div class="sl-track"><span class="sl-blk snd" style="left:${pc(at)}%;width:${Math.max(3, 100 - pc(at))}%" title="${esc(s.name)}"><b>Sound</b> ${esc(s.channels.filter((c) => c.on).map((c) => c.name).join(' + ') || 'no channel on')}</span></div></div>${s.channels.map((c) => `<div class="sl-ch"><span class="sl-name">&nbsp;</span><span class="small muted">Ch ${c.ch} ${esc(c.name)} · ${c.on ? 'on' : 'off'} in exports</span></div>`).join('')}`; };
    return `<section class="sl-group panel" data-g="${esc(g.gid)}"><div class="sl-gh"><input class="sl-gname" data-gname data-gid="${esc(g.gid)}" value="${esc(g.name)}" maxlength="60" aria-label="Group name" ${S.ro ? 'disabled' : ''}><span class="chip">${esc(g.state)}</span>${g.locked ? '<span class="chip">Locked</span>' : ''}<span class="muted small">${fmtS(g.span_s)} · ${g.angles.length} camera${g.angles.length === 1 ? '' : 's'}${g.waiting ? ' · waiting for the sound card' : ''}</span></div>
      <div class="sl-lanes"><div class="sl-ruler"><span class="sl-name"></span><div class="sl-track">${ticks(span).map((t) => `<span class="sl-tick" style="left:${pc(t)}%">${fmtS(t)}</span>`).join('')}</div></div>${g.angles.map(angle).join('')}${g.sound.map(snd).join('')}</div>
      <div class="sl-list">${g.angles.map((a) => `<button type="button" class="sl-li" data-blk data-gid="${esc(g.gid)}" data-vjob="${a.vjob}" data-vrel="${esc(a.vrel)}" aria-pressed="${sel(a)}" data-lv="${lvOf(a)}"><b>${esc(a.angle)}</b> · ${esc(stOf(a))} · starts ${(a.start_samples / RATE).toFixed(2)} s</button>`).join('')}${g.sound.map((s) => `<div class="sl-li static"><b>Sound</b> · ${esc(s.files.map((x) => x.name).join(', '))}</div>`).join('')}</div>
      ${(g.notes || []).length ? `<p class="muted small">${g.notes.map(esc).join(' ')}</p>` : ''}</section>`;
  }
  async function mcDo(path, body, ok) {
    const r = await post(path, body); if (!r.ok) { say(r.j.error || 'Could not do that.'); return false; }
    await load(); if (ok) say(ok); return true;
  }
  function onFocusOut(e) { const i = e.target; if (i.matches && i.matches('[data-gname]') && i.value.trim() !== i.defaultValue.trim()) renameGroup(i); }
  async function renameGroup(i) { const r = await post('/mc/rename', { gid: i.dataset.gid, name: i.value.trim() }); say(r.ok ? 'Group name saved.' : (r.j.error || 'Could not save the name.')); if (r.ok) await load(); else i.value = i.defaultValue; }
  async function onClick(e) {
    const blk = e.target.closest('[data-blk]');
    if (blk) {
      L.sel = { gid: blk.dataset.gid, vjob: +blk.dataset.vjob, vrel: blk.dataset.vrel }; paint();
      const keep = [...$$('[data-blk]')].find((x) => x.dataset.vrel === blk.dataset.vrel && x.dataset.vjob === blk.dataset.vjob && x.offsetParent !== null); if (keep) keep.focus(); return;
    }
    const nu = e.target.closest('[data-nu]'); if (nu) { const s = findSel(); if (!s) return; const n = +nu.dataset.nu; await mcDo('/mc/nudge', { gid: s.g.gid, vjob: s.a.vjob, vrel: s.a.vrel, delta_frames: n }, `Moved ${s.a.angle} by ${n} frame${Math.abs(n) === 1 ? '' : 's'}. The group stays as you set it until you send it back to automatic.`); const b = $(`[data-nu="${nu.dataset.nu}"]`); if (b) b.focus(); return; }
    if (e.target.closest('#sl-split')) { const s = findSel(); if (s && await mcDo('/mc/split', { gid: s.g.gid, vjob: s.a.vjob, vrel: s.a.vrel }, s.a.angle + ' is out of the group.')) { L.sel = null; paint(); } return; }
    if (e.target.closest('#sl-rel')) { const s = findSel(); if (s) await mcDo('/mc/release', { gid: s.g.gid }, 'The group is automatic again.'); return; }
    const np = e.target.closest('[data-np]'); if (np && !np.disabled) {
      const s = findSel(), n = L.d.not_placed[+np.dataset.np]; if (!s || !n) return;
      await mcDo('/mc/regroup', { members: s.g.angles.map((a) => ({ vjob: a.vjob, vrel: a.vrel })).concat([{ vjob: n.vjob, vrel: n.vrel }]), anchor: s.g.anchor && s.g.anchor.kind === 'recorder' ? { ajob: s.g.anchor.key[0], arel: s.g.anchor.key[1] } : undefined, name: s.g.name }, n.name + ' is in the group.');
    }
  }

  if (typeof VIEWS !== 'undefined') {
    const s0 = VIEWS.setup;
    VIEWS.setup = async () => { await s0(); await tcPanel().catch(console.error); await namesPanel().catch(console.error); };
    VIEWS.lanes = viewLanes;
    if (typeof TABOF !== 'undefined') TABOF.lanes = 'reports';
  }
  window.DITSound = { viewLanes, namesPanel };
})();
