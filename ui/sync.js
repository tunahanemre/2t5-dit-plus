'use strict';
/* Sound / video linking inside the Clips row (round-6 components, no restyling): a chip per linked file (colour = the sound file's group, so every clip that shares one WAV
   shares the colour), sound QC chips, and in the open editor: the link detail (method, confidence, offset in frames and samples, lane / order / gap, drift, lock) with
   nudge, unpair, re-pair and release, the sound facts and tracks with a Play button each, and the wild / room tone / false start flags. "Export to NLE" next to Make report.
   No native dialog. Uses $, $$, esc, api, toast, KIT, S, VIEWS. */
(() => {
  const hue = (g) => { let h = 0; for (const ch of String(g || '')) h = (h * 31 + ch.charCodeAt(0)) % 360; return h; };
  const col = (g) => `hsl(${hue(g)} 55% 48%)`;
  const off = (f) => (f == null ? '' : (f >= 0 ? '+' : '') + (+f).toFixed(2) + ' fr');
  const sec = (x) => (x == null ? '' : (+x).toFixed(2) + ' s');

  function chips(c) {
    const out = [], lk = c.link;
    if (lk && lk.links && lk.links.length) {
      lk.links.forEach((l) => out.push(`<button type="button" class="chip val sync" data-link="${esc(l.pair)}" style="border-left:3px solid ${col(l.group)}" title="${esc(l.method)}, confidence ${l.confidence}${l.locked ? ', set by hand' : ''}">${c.kind === 'sound' ? 'video' : 'synced'} ${esc(l.other.name)} · ${esc(l.method)} ${esc(off(l.offset_frames))}${l.locked ? ' · locked' : ''}${l.drift_flag ? ' · drift' : ''}</button>`));
    } else if (lk && lk.state === 'candidates') out.push(`<button type="button" class="chip warn sync" data-link="cand">${(lk.cands || []).length} possible ${c.kind === 'sound' ? 'video' : 'sound'} match${(lk.cands || []).length === 1 ? '' : 'es'}</button>`);
    else if (c.kind === 'sound' || (c.kind === 'video' && lk && lk.state !== 'pending')) out.push(`<button type="button" class="chip sync" data-link="none">${c.kind === 'sound' ? 'no video linked' : 'no sound linked'}</button>`);
    const s = c.sound;
    if (s) {
      (s.chips || []).forEach((q) => out.push(`<span class="chip ${q.level === 'bad' ? 'bad' : 'warn'}" title="${esc(q.text)}">${esc(q.id === 'rate' ? s.rate + ' Hz' : q.id)}</span>`));
      const fl = s.flags || {}, u = (n) => (c.user && c.user[n] && c.user[n].v) || fl[n];
      [['wild', 'wild track'], ['roomtone', 'room tone'], ['falsestart', 'false start'], ['nogood', 'no good']].forEach(([k, t]) => { if (u(k)) out.push(`<span class="chip val">${t}</span>`); });
      if (fl.circled) out.push('<span class="chip val">circled</span>');
    }
    return out.join('');
  }

  function linkDetail(c) {
    const lk = c.link || { links: [], cands: [] }, ro = S.ro ? 'disabled' : '';
    const rows = (lk.links || []).map((l) => `<div class="small" data-pair="${esc(l.pair)}"><b style="color:${col(l.group)}">${esc(l.other.name)}</b> · ${esc(l.method)} · confidence ${(+l.confidence).toFixed(2)} · offset ${esc(off(l.offset_frames))} (${l.offset_samples} samples)
        · lane ${l.lane}${l.seq > 1 || l.gap_s != null ? ', part ' + l.seq + (l.gap_s != null ? ', gap ' + sec(l.gap_s) : '') : ''} · covers ${sec(l.seg && l.seg[0])} to ${sec(l.seg && l.seg[1])}${l.drift_frames != null ? ' · drift ' + l.drift_frames + ' fr' + (l.drift_flag ? ' (over 1 frame)' : '') : ''}${l.locked ? ' · set by hand' : ''}
        ${c.kind === 'video' ? `<button class="btn ghost" data-nudge="-1" data-a2="${l.other.job_id}" data-r2="${esc(l.other.rel)}" ${ro}>-1 fr</button><button class="btn ghost" data-nudge="1" data-a2="${l.other.job_id}" data-r2="${esc(l.other.rel)}" ${ro}>+1 fr</button>` : ''}
        <button class="btn ghost" data-unpair data-a2="${l.other.job_id}" data-r2="${esc(l.other.rel)}" data-side="${c.kind}" ${ro}>Unpair</button>${(l.notes || []).map((n) => `<div class="muted">${esc(n)}</div>`).join('')}</div>`).join('');
    const cands = (lk.cands || []).map((x) => `<div class="small">${esc(x.other ? x.other.name : x.aname)} · score ${(+x.score).toFixed(2)}${x.method ? ' · ' + esc(x.method) : ''}
        <button class="btn ghost" data-pairto data-a2="${x.other ? x.other.job_id : x.ajob}" data-r2="${esc(x.other ? x.other.rel : x.arel)}" data-side="${c.kind}" ${ro}>Pair</button></div>`).join('');
    const rel = lk.locked ? `<button class="btn ghost" data-release ${ro}>Give back to automatic matching</button>` : '';
    return `<div class="cl-link"><h4>${c.kind === 'sound' ? 'Linked video' : 'Linked sound'}</h4>${rows || '<div class="small muted">Nothing linked yet. It matches by itself as soon as the evidence is there.</div>'}${cands ? '<div class="small muted">Other candidates</div>' + cands : ''}${rel}</div>`;
  }

  function soundDetail(c) {
    const s = c.sound; if (!s) return '';
    const ro = S.ro ? 'disabled' : '', tr = (s.tracks || []).map((t, i) => `<tr><td>${t.ch}</td><td>${esc(t.name)}</td><td>${t.peak_db}</td><td>${t.rms_db}</td><td>${t.lufs == null ? '?' : t.lufs}</td><td>${t.dead ? 'dead' : t.clipped ? 'clipping' : 'ok'}</td>
        <td><button class="btn ghost" data-play="${t.ch}">Play</button></td></tr>`).join('');
    const on = (k) => !!((c.user && c.user[k] && c.user[k].v) || (s.flags || {})[k]);
    const fb = [['wild', 'Wild track'], ['roomtone', 'Room tone'], ['falsestart', 'False start']].map(([k, t]) => `<button type="button" class="flagb" data-sflag="${k}" aria-pressed="${on(k)}" ${ro}>${t}</button>`).join('');
    return `<div class="cl-snd"><h4>Sound</h4><div class="small muted">${esc([s.rate && s.rate + ' Hz', s.bits && s.bits + ' bit', s.channels && s.channels + ' ch', s.tc_label && 'TC ' + s.tc_label + (s.tc_source ? ' (' + s.tc_source + ')' : ''), (s.recorder && (s.recorder.make || '') + ' ' + (s.recorder.model || '')).trim()].filter(Boolean).join(' · '))}</div>
      <div class="row">${fb}<button class="btn" data-play="mix">Play mix</button></div>
      ${tr ? `<table class="small"><tr><th>Ch</th><th>Track</th><th>Peak dBFS</th><th>RMS dBFS</th><th>LUFS</th><th>State</th><th></th></tr>${tr}</table>` : ''}
      ${(s.chips || []).map((q) => `<div class="small ${q.level === 'bad' ? 'bad' : ''}">${esc(q.text)}</div>`).join('')}<div class="cl-play"></div></div>`;
  }

  const detail = (c) => (c.kind === 'sound' ? soundDetail(c) : '') + (c.kind === 'video' || c.kind === 'sound' ? linkDetail(c) : '');

  /* returns true when the click was ours */
  function click(e, c, reload) {
    const b = e.target.closest && e.target.closest('button'); if (!b || !c) return false;
    const post = async (path, body, msg) => { try { await api(path, body); if (msg) toast(msg); await reload(); } catch (er) { toast(er.message, 5000); } };
    const me = { vjob: c.job_id, vrel: c.rel };
    if (b.dataset.link !== undefined) { const row = b.closest('.clr'); const o = row && $('[data-open]', row); if (o && o.getAttribute('aria-expanded') !== 'true') o.click(); return true; }
    if (b.dataset.play) { const host = $('.cl-play', b.closest('.clr')); if (host) host.innerHTML = `<audio controls autoplay preload="none" src="/api/audio/${c.job_id}/${encodeURIComponent(c.rel)}?track=${encodeURIComponent(b.dataset.play)}"></audio>`; return true; }
    if (b.dataset.sflag) { const k = b.dataset.sflag, on = b.getAttribute('aria-pressed') !== 'true'; post('/clip/fields', { job_id: c.job_id, rel: c.rel, fields: { [k]: on } }); return true; }
    if (b.dataset.nudge) { post('/sync/nudge', { ...me, ajob: +b.dataset.a2, arel: b.dataset.r2, delta_frames: +b.dataset.nudge }, 'Offset moved by hand: locked against the automatic matching'); return true; }
    if (b.dataset.unpair !== undefined) { const v = b.dataset.side === 'video' ? me : { vjob: +b.dataset.a2, vrel: b.dataset.r2 }; post('/sync/unpair', { ...v, ajob: b.dataset.side === 'video' ? +b.dataset.a2 : c.job_id, arel: b.dataset.side === 'video' ? b.dataset.r2 : c.rel }, 'Unpaired by hand: locked'); return true; }
    if (b.dataset.pairto !== undefined) { const v = b.dataset.side === 'video' ? { vjob: c.job_id, vrel: c.rel, ajob: +b.dataset.a2, arel: b.dataset.r2 } : { vjob: +b.dataset.a2, vrel: b.dataset.r2, ajob: c.job_id, arel: c.rel }; post('/sync/pair', v, 'Paired by hand: locked'); return true; }
    if (b.dataset.release !== undefined) { const v = c.kind === 'video' ? me : null; if (v) post('/sync/release', v, 'Back to automatic matching'); else (c.link.links || []).forEach((l) => post('/sync/release', { vjob: l.other.job_id, vrel: l.other.rel })); return true; }
    return false;
  }

  /* ---------- Export to NLE ---------- */
  async function nleDialog() {
    const [tg, pr] = await Promise.all([api('/export/nle/targets'), api('/projects')]);
    const cur = S.st && S.st.project, det = cur ? await api('/project/' + cur.id).catch(() => null) : null, days = det ? det.days : [];
    const X = { target: 'fcpx', scope: days.length ? 'day' : 'project' };
    const names = { fcpx: 'Final Cut Pro (FCPXML)', premiere: 'Premiere Pro (FCP7 XML)', resolve: 'DaVinci Resolve (FCP7 XML)', avid: 'Avid (ALE' + (tg.aaf ? ' + AAF' : '') + ')', edl: 'EDL (CMX3600)' };
    const dlg = KIT.dialog({ title: 'Export to NLE', html: '<div id="nroot"></div>' }), root = $('#nroot', dlg.el);
    function paint() {
      root.innerHTML = `<div id="nmsg" class="note" hidden role="status"></div>
        <fieldset><legend>Target</legend><div class="row">${Object.entries(names).map(([k, t]) => `<label class="chk"><input type="radio" name="n-t" value="${k}" ${X.target === k ? 'checked' : ''}> ${esc(t)}</label>`).join('')}</div></fieldset>
        <fieldset><legend>Scope</legend><div class="row"><label class="chk"><input type="radio" name="n-s" value="day" ${X.scope === 'day' ? 'checked' : ''} ${days.length ? '' : 'disabled'}> Day</label><label class="chk"><input type="radio" name="n-s" value="project" ${X.scope === 'project' ? 'checked' : ''}> Project</label>
          ${X.scope === 'day' ? `<select id="n-day">${days.map((d) => `<option value="${d.id}">D${String(d.n).padStart(2, '0')} ${esc(d.date)}</option>`).join('')}</select>` : `<select id="n-proj">${pr.projects.map((p) => `<option value="${p.id}" ${cur && p.id === cur.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select>`}</div></fieldset>
        <div class="muted small">Only video clips with sound linked are exported: video and sound aligned, the camera's own audio kept but switched off, scene / shot / take / notes as metadata, one bin and one sequence per day.</div>
        <div class="dlg-foot"><span class="why" id="n-why"></span><button class="btn" data-dlg-x2>Close</button><button class="btn pri" id="n-go" ${S.ro ? 'disabled' : ''}>Export</button></div>`;
    }
    root.addEventListener('change', (e) => { if (e.target.name === 'n-t') X.target = e.target.value; if (e.target.name === 'n-s') { X.scope = e.target.value; paint(); } });
    root.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.dlgX2 !== undefined) dlg.close();
      if (b.id === 'n-go') {
        const msg = $('#nmsg', root); b.disabled = true; KIT.say(msg, 'Exporting...', '');
        const scope = X.scope === 'day' ? { kind: 'day', id: +$('#n-day', root).value } : { kind: 'project', id: +$('#n-proj', root).value };
        try {
          const r = await api('/export/nle', { target: X.target, scope });
          KIT.say(msg, `${r.clips} clip${r.clips === 1 ? '' : 's'} exported: ${r.files.map((f) => f.split('/').pop()).join(', ')}. ${(r.warnings || []).join(' ')}`, 'ok');
          if (window.DITExport && window.DITExport.note) window.DITExport.note(r);
        } catch (er) { KIT.say(msg, er.message, 'bad'); }
        b.disabled = false;
      }
    });
    paint();
  }
  document.addEventListener('click', (e) => { const b = e.target.closest && e.target.closest('[data-a="nle"]'); if (b) nleDialog().catch((er) => toast(er.message, 5000)); });
  window.DITSync = { chips, detail, click, nle: nleDialog };
})();
