'use strict';
/* Export dialog, round 5: report type, layout / role preset, scope (chosen clips, card, day, project), 1 or 3 thumbnails, CSV options, the ALE wizard
   (frame rate read from the clips; mixed rates are refused until a project rate is chosen), filename preset and the remembered folder. Files are only
   ever created, never overwritten (a clash gets -2, -3). Saved through GET /api/export/options and POST /api/export. In-page messages only. */
(() => {
  const ALE_COPY = [['A', 'Copy A'], ['B', 'Copy B'], ['D', 'Drive copy'], ['source', 'The card (source path)']];
  const MATCH_TXT = { source_file: 'Source file name', reel_tape: 'Reel / tape', source_file_tape: 'Source file + tape', source_noext_tape: 'Source file without extension + tape', clip_name_tape: 'Clip name + tape' };
  const FNAME_TXT = { 'report-scope-date': 'Report - scope - date-time', 'scope-report': 'Scope - report', 'date-scope-report': 'Date - scope - report', 'project-scope-report-date': 'Project scope report date' };
  const seg = (name, items, cur, dis) => `<span class="seg" role="radiogroup">${items.map(([v, l]) => `<label><input type="radio" name="${name}" value="${esc(v)}" ${String(v) === String(cur) ? 'checked' : ''} ${dis && dis.includes(String(v)) ? 'disabled' : ''}><span>${esc(l)}</span></label>`).join('')}</span>`;
  const chk = (id, label, on) => `<label class="chk"><input type="checkbox" id="${id}" ${on ? 'checked' : ''}> ${label}</label>`;
  const fmtFps = (x) => String(+(+x).toFixed(3));

  async function open(ctx) {
    ctx = ctx || {};
    const [o, lib, pr] = await Promise.all([api('/export/options'), api('/library?q=&limit=20000'), api('/projects')]);
    const clips = lib.clips, chosen = ctx.clips || [], cur = S.st && S.st.project;
    const det = cur ? await api('/project/' + cur.id).catch(() => null) : null;
    const cards = [...new Map(clips.map((c) => [c.job_id, c.card || ('job ' + c.job_id)])).entries()];
    const days = det ? det.days : [];
    const X = { report: ctx.report || 'clips', fmt: 'html', scope: chosen.length ? 'clip' : (ctx.scope || (days.length ? 'day' : 'card')), fpsPick: '', card: (cards[0] || [''])[0], proj: cur ? cur.id : (pr.projects[0] || {}).id, day: (days[0] || {}).id };
    const pname = (id) => (pr.projects.find((p) => p.id == id) || {}).name || '';
    const dlg = KIT.dialog({ title: 'Export a report', wide: true, html: '<div id="xroot"></div>' });
    const root = $('#xroot', dlg.el);

    const scopeClips = () => X.scope === 'clip' ? chosen : X.scope === 'card' ? clips.filter((c) => String(c.job_id) === String(X.card)) : X.scope === 'project' ? clips.filter((c) => String(c.project_id) === String(X.proj)) : null;
    const scopeLabel = () => X.scope === 'clip' ? (chosen.length === 1 ? chosen[0].name : chosen.length + ' clips') : X.scope === 'card' ? (cards.find(([id]) => String(id) === ($('#x-card') || {}).value) || [0, 'card'])[1]
      : X.scope === 'day' ? (() => { const d = days.find((x) => String(x.id) === ($('#x-day') || {}).value); return d ? 'D' + String(d.n).padStart(2, '0') + ' ' + d.date : 'day'; })() : pname(($('#x-proj') || {}).value);
    const stamp = () => { const d = new Date(), p = (n) => String(n).padStart(2, '0'); return [d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()), p(d.getHours()) + p(d.getMinutes())]; };
    const example = () => {
      const tpl = ($('#x-fcustom') && $('#x-fcustom').value.trim()) || o.filename_presets[($('#x-fpre') || {}).value] || o.filename_presets['report-scope-date'];
      const [d, t] = stamp(), ext = X.report === 'ale' ? 'ale' : X.fmt;
      const base = tpl.replace(/\{report\}/g, o.reports[X.report]).replace(/\{scope\}/g, scopeLabel()).replace(/\{project\}/g, pname(cur && cur.id) || '').replace(/\{date\}/g, d).replace(/\{time\}/g, t);
      return base.replace(/[^\w .,()+-]+/g, '_').replace(/^[ .]+|[ .]+$/g, '') + '.' + ext;
    };

    function paint() {
      const fmts = o.formats[X.report]; if (!fmts.includes(X.fmt)) X.fmt = fmts[0];
      const noClip = ['volume', 'shootday'].includes(X.report), dis = noClip ? ['clip'] : [];
      if (noClip && X.scope === 'clip') X.scope = days.length ? 'day' : 'card';
      const csv = X.fmt === 'csv', ale = X.report === 'ale';
      const rates = rates0();
      if (X.report === 'ale' && rates && rates.length > 1 && !X.fpsPick && !chosenRates) { const cn = common(scopeClips() || []); if (cn.length > 1) X.fpsPick = fmtFps(cn[0][0]); }
      const scopeSel = X.scope === 'card' ? `<select id="x-card" aria-label="Card">${cards.map(([id, n]) => `<option value="${id}" ${String(id) === String(X.card) ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select>`
        : X.scope === 'day' ? (days.length ? `<select id="x-day" aria-label="Shooting day">${days.map((d) => `<option value="${d.id}" ${String(d.id) === String(X.day) ? 'selected' : ''}>D${String(d.n).padStart(2, '0')} ${esc(d.date)}</option>`).join('')}</select>` : '<span class="muted">No shooting day yet.</span>')
        : X.scope === 'project' ? `<select id="x-proj" aria-label="Project">${pr.projects.map((p) => `<option value="${p.id}" ${String(p.id) === String(X.proj) ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select>`
        : `<span class="chip ok">${chosen.length} clip${chosen.length === 1 ? '' : 's'} chosen in the Library</span>`;
      const keep = {}, rk = {}; $$('input,select', root).forEach((e) => { if (e.id) keep[e.id] = e.type === 'checkbox' ? e.checked : e.value; if (e.dataset.ag) keep['ag-' + e.dataset.ag] = e.checked; });
      $$('input[type=radio]:checked', root).forEach((r) => { rk[r.name] = r.value; });
      root.innerHTML = `<div id="xmsg" class="note" hidden role="status"></div>
        <fieldset><legend>1 · What</legend><div class="row"><span class="seg-wrap">${seg('x-report', Object.entries(o.reports), X.report)}</span></div>
          <div class="row"><label class="f">Format${seg('x-fmt', fmts.map((f) => [f, f.toUpperCase()]), X.fmt)}</label>
          ${['clips', 'contact'].includes(X.report) || (X.report === 'thumbs') ? `<label class="f">${X.report === 'thumbs' ? 'Card layout per clip (optional)' : 'Layout / role preset'}<select id="x-layout">${X.report === 'thumbs' ? '<option value="">Pictures only</option>' : ''}${o.layouts.map((l) => `<option ${l === 'Standard' && X.report !== 'thumbs' ? 'selected' : ''}>${esc(l)}</option>`).join('')}</select></label>` : ''}
          ${X.report === 'volume' ? `<label class="f">Volume<select id="x-role"><option value="source">The card</option><option value="A">Copy A</option><option value="B">Copy B</option><option value="D">Drive copy</option></select></label>` : ''}</div>
          ${X.report === 'clips' ? `<div class="row"><label class="f">Thumbnail columns${seg('x-th', [['0', 'None'], ['1', '1 (poster)'], ['3', '3 (first / custom / last)']], rk['x-th'] || '3', csv ? ['1', '3'] : [])}</label>${csv ? '<span class="muted small">A CSV never carries pictures.</span>' : ''}</div>` : ''}
          ${!ale ? `<div class="row">${chk('x-pinfo', 'Production Info box', keep['x-pinfo'])}${chk('x-hide', 'Hide empty summary rows', keep['x-hide'])}${chk('x-nosc', 'Ignore sidecars and documents', keep['x-nosc'])}${chk('x-noau', 'Ignore audio clips', keep['x-noau'])}</div>` : ''}</fieldset>
        <fieldset><legend>2 · Scope</legend><div class="row">${seg('x-scope', [['clip', 'Chosen clips' + (chosen.length ? ' (' + chosen.length + ')' : '')], ['card', 'Card'], ['day', 'Day'], ['project', 'Project']], X.scope, dis.concat(chosen.length ? [] : ['clip']))}${scopeSel}</div>
          ${!chosen.length ? '<div class="muted small">Tick clips in the Library to export just those (Export... there takes the ticked ones).</div>' : ''}${noClip ? `<div class="muted small">${o.reports[X.report]} is built for a whole card, day or project, not single clips.</div>` : ''}</fieldset>
        ${ale ? aleHtml(rates, keep) : ''}
        ${csv ? `<fieldset><legend>CSV options</legend><div class="row"><label class="f">Separator${seg('x-sep', [['auto', 'Automatic'], [',', 'Comma'], [';', 'Semicolon'], ['tab', 'Tab']], rk['x-sep'] || o.csv.sep)}</label><label class="f">Quotes${seg('x-quote', [['all', 'Every value'], ['minimal', 'Only when needed']], rk['x-quote'] || o.csv.quote)}</label></div>
          <div class="row">${chk('x-tc', 'Timecodes kept as text', o.csv.tc_as_string)}${chk('x-iso', 'ISO dates with time zone', o.csv.iso_dates)}${chk('x-raw', 'Raw seconds and bytes', o.csv.raw_numbers)}</div><div class="muted small">Automatic uses a semicolon where this Mac writes decimals with a comma.</div></fieldset>` : ''}
        <fieldset><legend>3 · File</legend><div class="row"><label class="f">Filename<select id="x-fpre">${Object.keys(o.filename_presets).map((k) => `<option value="${esc(k)}">${esc(FNAME_TXT[k] || k)}</option>`).join('')}</select></label>
          <label class="f">or your own, with {report} {scope} {project} {date} {time}<input id="x-fcustom" size="34" placeholder="{project} {scope} {report}"></label></div>
          <div class="pre" id="x-ex" aria-live="polite"></div>
          <div class="row"><label class="f" style="flex:1 1 320px">Folder (remembered)<input id="x-folder" style="width:100%" value="${esc(keep['x-folder'] || o.folder)}" spellcheck="false"></label></div>
          <div class="muted small">The folder must already exist. Nothing is overwritten: a name that is taken gets -2, -3. Never a protected drive.</div></fieldset>
        <div class="dlg-foot"><span class="muted small grow" id="x-sum" role="status"></span><button class="btn" data-dlg-x2>Close</button><button class="btn pri" id="x-go" ${S.ro ? 'disabled' : ''}>Export</button></div><div id="xres"></div>`;
      $$('input,select', root).forEach((e) => { if (e.id && e.id in keep && e.type !== 'radio') { if (e.type === 'checkbox') e.checked = keep[e.id]; else e.value = keep[e.id]; } });
      sync(rates);
    }
    function aleHtml(rates, keep) {
      let fps;
      if (rates == null) fps = '<div class="expl">The frame rate is read from the clips when the file is made. If the day holds different rates the export stops and asks you to choose one here.</div>';
      else if (!rates.length) fps = '<div class="expl">No frame rate found in these clips: the studio default (25 fps) is used.</div>';
      else if (rates.length === 1) fps = `<div class="note ok">Frame rate from the clips: <b>${fmtFps(rates[0])} fps</b> (written as it is: 23.976 stays 23.976).</div>`;
      else {
        const cn = common(scopeClips() || []), top = cn.length ? fmtFps(cn[0][0]) : '';
        fps = `<div class="note bad"><b>Mixed frame rates.</b> ${cn.length ? cn.map(([r, n]) => n + ' clip' + (n > 1 ? 's' : '') + ' at ' + fmtFps(r) + ' fps').join(', ') : rates.map(fmtFps).join(', ') + ' fps'}. An ALE has one rate. ${top ? 'The most common is chosen for you: change it if the project runs at another rate.' : 'Choose the project frame rate below.'}</div>
          <div class="row"><label class="f">Project frame rate${seg('x-fps', rates.map((r) => [fmtFps(r), fmtFps(r) + ' fps' + (fmtFps(r) === top ? ' (most common)' : '')]), X.fpsPick)}</label></div>`;
      }
      return `<fieldset><legend>ALE wizard</legend>${fps}
        <div class="row"><label class="f">File path points to<select id="x-copy">${ALE_COPY.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select></label>
        <label class="f">Match clips by<select id="x-match">${o.ale.match.map((m) => `<option value="${m}">${esc(MATCH_TXT[m] || m)}</option>`).join('')}</select></label>
        <label class="f">Name column<select id="x-aname"><option value="">Clip name</option><option value="file_name">File name with extension</option></select></label></div>
        <div class="muted small" style="margin-top:6px">Columns to include (General is always there)</div><div class="row">${o.ale.groups.map(([k, l]) => `<label class="chk"><input type="checkbox" data-ag="${esc(k)}" ${k === 'general' ? 'checked disabled' : (keep['ag-' + k] != null ? (keep['ag-' + k] ? 'checked' : '') : (o.ale.default_groups.includes(k) ? 'checked' : ''))}> ${esc(l)}</label>`).join('')}</div></fieldset>`;
    }
    function sync(rates) {
      $('#x-ex', root).textContent = example();
      const ale = X.report === 'ale', blocked = ale && rates && rates.length > 1 && !X.fpsPick;
      const go = $('#x-go', root); go.disabled = S.ro || blocked;
      const sm = $('#x-sum', root); sm.className = blocked ? 'why' : 'muted small grow'; sm.textContent = blocked ? 'Choose the project frame rate to continue.' : `${o.reports[X.report]} as ${(ale ? 'ALE' : X.fmt.toUpperCase())} · ${scopeLabel()}`;
    }
    const scopeBody = () => X.scope === 'clip' ? { kind: 'clip', clips: chosen.map((c) => ({ job_id: c.job_id, rel: c.rel })).concat(...chosen.map((c) => (c.rels || []).filter((r) => r !== c.rel).map((r) => ({ job_id: c.job_id, rel: r })))) }
      : { kind: X.scope === 'card' ? 'job' : X.scope, id: +$(X.scope === 'card' ? '#x-card' : X.scope === 'day' ? '#x-day' : '#x-proj', root).value };
    async function run() {
      const msg = $('#xmsg', root), spec = { report: X.report, format: X.fmt, scope: scopeBody(), folder: $('#x-folder', root).value.trim(), filename_preset: $('#x-fpre', root).value };
      const ct = $('#x-fcustom', root).value.trim(); if (ct) spec.filename_template = ct;
      const lay = $('#x-layout', root); if (lay && lay.value) { if (X.report === 'thumbs') spec.opts = { ...(spec.opts || {}), card_layout: lay.value }; else spec.layout = lay.value; }
      if (X.report === 'volume') spec.role = $('#x-role', root).value;
      if (X.report !== 'ale') {
        spec.opts = { ...(spec.opts || {}), production_info: $('#x-pinfo', root).checked, hide_empty: $('#x-hide', root).checked, ignore_sidecars: $('#x-nosc', root).checked, ignore_audio: $('#x-noau', root).checked };
        const th = (document.querySelector('input[name="x-th"]:checked') || {}).value; if (th && th !== '0' && X.fmt !== 'csv') spec.opts.thumb_cols = +th;
      } else {
        spec.ale = { groups: $$('[data-ag]', root).filter((e) => e.checked).map((e) => e.dataset.ag), copy: $('#x-copy', root).value, match: $('#x-match', root).value };
        if ($('#x-aname', root).value) spec.ale.name = $('#x-aname', root).value;
        const pick = (document.querySelector('input[name="x-fps"]:checked') || {}).value; if (pick) spec.ale.project_fps = pick;
      }
      if (X.fmt === 'csv') spec.csv = { sep: (document.querySelector('input[name="x-sep"]:checked') || {}).value, quote: (document.querySelector('input[name="x-quote"]:checked') || {}).value, tc_as_string: $('#x-tc', root).checked, iso_dates: $('#x-iso', root).checked, raw_numbers: $('#x-raw', root).checked };
      const go = $('#x-go', root); go.disabled = true; KIT.say(msg, 'Writing...', '');
      try {
        const r = await api('/export', spec); o.folder = r.folder;
        KIT.say(msg, `Done: ${r.files.length} file${r.files.length > 1 ? 's' : ''} written to ${r.folder}`, 'ok');
        $('#xres', root).innerHTML = `<h2 class="sec">Written</h2><table>${r.files.map((f) => `<tr><td class="mono">${esc(f.split('/').pop())}</td></tr>`).join('')}</table>${(r.warnings || []).map((w) => `<div class="note">${esc(w)}</div>`).join('')}`;
      } catch (e) {
        $('#xres', root).innerHTML = '';
        const m = X.report === 'ale' && /frame rates/i.test(e.message) && e.message.match(/\(([\d., ]+)\)/);
        if (m && !chosenRates) { chosenRates = m[1].split(',').map((x) => +x.trim()).filter(Boolean); paint(); KIT.say($('#xmsg', root), e.message, 'bad'); return; }
        KIT.say(msg, e.message, 'bad');
      } finally { go.disabled = false; sync(rates0()); }
    }
    let chosenRates = null; const rates0 = () => { const sc = scopeClips(); return chosenRates || (sc ? [...new Set(sc.map((c) => c.fps).filter(Boolean).map((f) => +(+f).toFixed(3)))].sort((a, b) => a - b) : null); };
    root.addEventListener('change', (e) => {
      const t = e.target;
      if (t.name === 'x-report') { X.report = t.value; X.fmt = o.formats[X.report][0]; paint(); return; }
      if (t.name === 'x-fmt') { X.fmt = t.value; paint(); return; }
      if (t.name === 'x-scope') { X.scope = t.value; chosenRates = null; X.fpsPick = ''; paint(); return; }
      if (t.name === 'x-fps') { X.fpsPick = t.value; sync(rates0()); return; }
      if (t.id === 'x-card' || t.id === 'x-day' || t.id === 'x-proj') { X[t.id.slice(2) === 'proj' ? 'proj' : t.id.slice(2)] = t.value; chosenRates = null; X.fpsPick = ''; paint(); return; }
      sync(rates0());
    });
    root.addEventListener('input', () => sync(rates0()));
    root.addEventListener('click', (e) => { const b = e.target.closest('button'); if (!b) return; if (b.id === 'x-go') run(); if (b.dataset.dlgX2 !== undefined) dlg.close(); });
    paint();
  }
  /* ---------- Make report: Scope, Look, Make. Everything else is under Options. ---------- */
  const LOOKS = [['clips3', 'Clips, 3 thumbnails'], ['contact', 'Contact print'], ['soundlog', 'Sound log'], ['ale', 'ALE'], ['csv', 'CSV'], ['soundcsv', 'Sound log CSV']];
  const made = [];
  const common = (clips) => { const c = new Map(); clips.forEach((x) => { if (x.fps) { const k = +(+x.fps).toFixed(3); c.set(k, (c.get(k) || 0) + 1); } }); return [...c.entries()].sort((a, b) => b[1] - a[1] || a[0] - b[0]); };
  function paintMade() {
    const h = $('#mkres'); if (!h) return;
    h.innerHTML = made.map((m) => `<div class="mkrow"><span class="okline" aria-hidden="true">&#10003;</span><div class="grow"><b>${esc(m.name)}</b><div class="mono muted">${esc(m.folder)}</div>${(m.warnings || []).map((w) => `<div class="small">${esc(w)}</div>`).join('')}</div><button class="btn" data-copy="${esc(m.folder + '/' + m.name)}">Copy path</button>${S.ro ? '' : `<button class="btn" data-fopen="${esc(m.folder + '/' + m.name)}">Open</button><button class="btn" data-fopen="${esc(m.folder + '/' + m.name)}" data-reveal="1">Reveal in Finder</button>`}</div>`).join('');
  }
  async function make() {
    const [o, lib, pr] = await Promise.all([api('/export/options'), api('/library?q=&limit=20000'), api('/projects')]);
    const clips = lib.clips, cur = S.st && S.st.project, det = cur ? await api('/project/' + cur.id).catch(() => null) : null;
    const cards = [...new Map(clips.map((c) => [c.job_id, c.card || ('job ' + c.job_id)])).entries()].sort((a, b) => b[0] - a[0]), days = det ? det.days : [];
    const M = { scope: days.length ? 'day' : cards.length ? 'card' : 'project', look: 'clips3', fmt: 'html' };
    const dlg = KIT.dialog({ title: 'Make a report', html: '<div id="mroot"></div>' }), root = $('#mroot', dlg.el);
    const pick = () => M.scope === 'card' ? { kind: 'job', id: +($('#m-card', root) || {}).value } : M.scope === 'day' ? { kind: 'day', id: +($('#m-day', root) || {}).value } : { kind: 'project', id: +($('#m-proj', root) || {}).value };
    const inScope = () => { const p = pick(); return p.kind === 'job' ? clips.filter((c) => c.job_id === p.id) : p.kind === 'project' ? clips.filter((c) => c.project_id === p.id) : null; };
    /* a live mini-preview of the Sound report: circle, waveform, file, tracks, QC chips, linked video (from the clips in scope; nothing drawn when there is no sound file) */
    function soundPreview() {
      const sc = inScope() || clips, snd = sc.filter((c) => c.kind === 'sound').slice(0, 2);
      if (!snd.length) return '<div class="muted small" style="margin-top:8px">No sound files in this scope yet: the Sound report lists each one with its tracks, QC and linked video.</div>';
      const nm = (c) => String(c.name || c.rel).split('/').pop();
      return `<div class="srep" aria-label="Preview of the Sound report"><div class="srh"><b>Sound report</b><span class="muted small">${sc.filter((c) => c.kind === 'sound').length} file${sc.filter((c) => c.kind === 'sound').length === 1 ? '' : 's'}, first ${snd.length}</span></div>
        ${snd.map((c) => { const s = c.sound || {}, lk = ((c.link || {}).links || [])[0], circ = (s.flags || {}).circled || ((c.user || {}).flag || {}).v; return `<div class="srr"><i class="ring${circ ? ' on' : ''}" title="${circ ? 'circled take' : ''}"></i><span class="swv">${c.thumb ? `<img alt="" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : ''}</span><b>${esc(nm(c))}</b><span class="small muted">${esc((s.track_names || []).join(', '))}${lk ? ' · video ' + esc(lk.other.name) : ' · no video linked'}</span><span class="qcs">${((s.chips || []).map((q) => `<span class="chip ${q.level === 'bad' ? 'bad' : 'warn'}">${esc(q.id)}</span>`).join('')) || '<span class="chip ok">no QC issues</span>'}</span></div>`; }).join('')}</div>`;
    }
    /* one plain line per Look, shown in the same fixed-height slot as the Sound log preview, so changing the Look never moves the buttons */
    const HINT = { clips3: 'One page of clips, three thumbnails across.', contact: 'A contact sheet: a grid of thumbnails with names.', ale: 'A log file that Avid and DaVinci Resolve can import.', csv: 'A spreadsheet with one row per clip.' };
    function paint() {
      const keep = {}; $$('input,select', root).forEach((e) => { if (e.id) keep[e.id] = e.value; });
      /* a repaint must not collapse Options or drop the keyboard focus: remember both, put them back after */
      const wasOpen = !!($('#m-opt', root) || {}).open, ae = document.activeElement, fk = ae && ae !== document.body && root.contains(ae) ? (ae.type === 'radio' ? { r: ae.name } : ae.id ? { id: ae.id } : null) : null;
      const sel = M.scope === 'card' ? `<select id="m-card" aria-label="Card">${cards.map(([id, n]) => `<option value="${id}">${esc(n)}</option>`).join('')}</select>`
        : M.scope === 'day' ? (days.length ? `<select id="m-day" aria-label="Shooting day">${days.map((d) => `<option value="${d.id}">D${String(d.n).padStart(2, '0')} ${esc(d.date)}</option>`).join('')}</select>` : '<select id="m-day" aria-label="Shooting day" disabled><option>None yet</option></select>')
        : `<select id="m-proj" aria-label="Project">${pr.projects.map((p) => `<option value="${p.id}" ${cur && p.id === cur.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</select>`;
      const fmts = M.look === 'soundlog' ? ['html', 'pdf'] : M.look === 'clips3' || M.look === 'contact' ? (o.formats[M.look === 'contact' ? 'contact' : 'clips'] || ['html']).filter((f) => f !== 'csv') : [];
      root.innerHTML = `<div id="mmsg" class="note" hidden role="status"></div>
        <fieldset><legend>Scope</legend><div class="row">${seg('m-scope', [['card', 'Card'], ['day', 'Day'], ['project', 'Project']], M.scope)}${sel}</div></fieldset>
        <fieldset><legend>Look</legend><div class="row">${seg('m-look', LOOKS, M.look)}</div><div class="mprev">${M.look === 'soundlog' || M.look === 'soundcsv' ? soundPreview() : `<div class="muted small" style="margin-top:8px">${esc(HINT[M.look] || '')}</div>`}</div></fieldset>
        <details class="sec2" id="m-opt" style="margin-top:12px"><summary>Options</summary>
          ${fmts.length > 1 ? `<div class="row"><label class="f">Format${seg('m-fmt', fmts.map((f) => [f, f.toUpperCase()]), M.fmt)}</label></div>` : '<div class="row" aria-hidden="true" style="visibility:hidden"><label class="f">Format<span class="seg"><label><span>HTML</span></label><label><span>PDF</span></label></span></label></div>'}   <!-- the slot stays when a Look has one format, so the buttons below never move -->
          <div class="row"><label class="f">Filename<select id="m-fpre">${Object.keys(o.filename_presets).map((k) => `<option value="${esc(k)}">${esc(FNAME_TXT[k] || k)}</option>`).join('')}</select></label><label class="f">or your own, with {report} {scope} {project} {date} {time}<input id="m-fcustom" size="30" placeholder="{project} {scope} {report}"></label></div>
          <div class="row"><label class="f" style="flex:1 1 300px">Folder (remembered)<input id="m-folder" style="width:100%" value="${esc(keep['m-folder'] || o.folder)}" spellcheck="false"></label></div>
          <div class="row"><button class="linkbtn" id="m-all">All options (columns, layout, pictures)...</button></div></details>
        <div class="dlg-foot"><span class="why" id="m-why" role="status"></span><button class="btn" data-dlg-x2>Close</button><button class="btn pri" id="m-go" ${S.ro ? 'disabled' : ''}>Make</button></div>`;
      $$('input,select', root).forEach((e) => { if (e.id && keep[e.id] != null && e.type !== 'radio') e.value = keep[e.id]; });
      if (wasOpen) $('#m-opt', root).open = true;
      if (fk) { const el = fk.r ? $(`input[name="${fk.r}"]:checked`, root) : $('#' + fk.id, root); if (el) el.focus({ preventScroll: true }); }
      if (S.ro) $('#m-why', root).textContent = 'This page is read-only from here.';
      else if (!cards.length && M.scope === 'card') { $('#m-why', root).textContent = 'No card has been offloaded yet.'; $('#m-go', root).disabled = true; }
      else if (M.scope === 'day' && !days.length) { $('#m-why', root).textContent = 'There is no shooting day yet.'; $('#m-go', root).disabled = true; }
    }
    async function go() {
      const msg = $('#mmsg', root), btn = $('#m-go', root);
      const spec = { report: M.look === 'contact' ? 'contact' : 'clips', format: M.look === 'csv' || M.look === 'soundcsv' ? 'csv' : M.look === 'ale' ? o.formats.ale[0] : (($('input[name="m-fmt"]:checked', root) || {}).value || 'html'), scope: pick(), folder: $('#m-folder', root).value.trim(), filename_preset: $('#m-fpre', root).value };
      const ct = $('#m-fcustom', root).value.trim(); if (ct) spec.filename_template = ct;
      if (M.look === 'clips3') spec.opts = { thumb_cols: 3 };
      if (M.look === 'contact') spec.layout = 'Standard';
      if (M.look === 'soundlog' || M.look === 'soundcsv') { spec.report = 'clips'; spec.layout = 'Sound Log'; spec.opts = { only_sound: true }; }
      let note = '';
      if (M.look === 'ale') {
        spec.report = 'ale'; spec.ale = { groups: o.ale.default_groups, copy: 'A', match: o.ale.match[0] };
        const cl = inScope(); const rates = cl ? common(cl) : [];
        if (rates.length > 1) { spec.ale.project_fps = String(rates[0][0]); const other = rates.slice(1).reduce((s, r) => s + r[1], 0); note = `Frame rate ${rates[0][0]} fps (the most common). ${other} clip${other === 1 ? '' : 's'} differ.`; }
      }
      btn.disabled = true; KIT.say(msg, 'Making the report...', '');
      try {
        const r = await api('/export', spec); o.folder = r.folder;
        r.files.forEach((f) => made.unshift({ name: f.split('/').pop(), folder: r.folder, warnings: (note ? [note] : []).concat(r.warnings || []) }));
        paintMade(); dlg.close(); toast(r.files.length > 1 ? r.files.length + ' files made' : 'Report made: ' + r.files[0].split('/').pop(), 4000);
      } catch (e) {
        const bad = /folder|exist|permission|writ/i.test(e.message); if (bad) $('#m-opt', root).open = true;
        KIT.say(msg, e.message, 'bad'); btn.disabled = false;
      }
    }
    root.addEventListener('change', (e) => { const t = e.target; if (t.name === 'm-scope') { M.scope = t.value; paint(); } else if (t.name === 'm-look') { M.look = t.value; M.fmt = 'html'; paint(); } else if (t.name === 'm-fmt') M.fmt = t.value; });
    root.addEventListener('click', (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.id === 'm-go') go(); else if (b.dataset.dlgX2 !== undefined) dlg.close();
      else if (b.id === 'm-all') { dlg.close(); open({ scope: M.scope === 'project' ? 'project' : M.scope }).catch((er) => toast(er.message, 5000)); }
    });
    paint();
  }
  document.addEventListener('click', async (e) => { const f = e.target.closest && e.target.closest('[data-fopen]'); if (!f) return; try { await api('/export/open', { path: f.dataset.fopen, reveal: !!f.dataset.reveal }); } catch (er) { toast(er.message, 5000); } });   /* the Mac that made it opens it: loopback only */
  document.addEventListener('click', (e) => { const b = e.target.closest && e.target.closest('[data-copy]'); if (!b) return; (navigator.clipboard ? navigator.clipboard.writeText(b.dataset.copy) : Promise.reject()).then(() => toast('Path copied'), () => toast(b.dataset.copy, 6000)); });
  window.DITExport = { open, make, painted: paintMade };


  if (typeof VIEWS !== 'undefined') { const r0 = VIEWS.reports; VIEWS.reports = async () => { await r0(); paintMade(); }; }
})();
