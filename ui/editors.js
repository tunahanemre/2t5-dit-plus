'use strict';
/* In-page editors (round 3, item 3): expected camera settings per project / day / camera (Setup tab) and the report furniture - production header with logos,
   column layouts, presets, the preset run for every card (Reports tab). Everything is an in-page form with an in-page message; no native dialogs. */
(() => {
  const FIELDS = [
    ['fps', 'Frame rate', 'number', '25'], ['w', 'Width', 'number', '3840'], ['h', 'Height', 'number', '2160'], ['codec', 'Codec', 'text', 'ProRes 422 HQ'],
    ['bit_depth', 'Bit depth', 'number', '10'], ['transfer', 'Transfer / log', 'text', 'S-Log3'], ['audio_ch', 'Audio channels', 'number', '2'], ['make', 'Make', 'text', 'Sony'],
    ['setting', 'Setting / quality', 'text', ''], ['mbps', 'Data rate (Mbps)', 'number', '']];     /* "Card sizes in GB" was removed: no code ever used it (card safety spec C.5). Cards expected on a day: safety.js */
  const say = (id, t, bad) => { const m = document.getElementById(id); if (!m) return; m.hidden = false; m.className = 'note ' + (bad ? 'bad' : 'ok'); m.textContent = t; };
  const val = (e) => (e && e.value || '').trim();

  /* ---------- expected settings ---------- */
  async function expectedPanel() {
    const cur = S.st && S.st.project; const main = $('#main');
    if (!cur) return;
    const det = await api('/project/' + cur.id);
    const host = document.createElement('div'); host.id = 'exp-host';
    host.innerHTML = `<h2 class="sec">Expected camera settings (information only: a clip that differs is flagged, never blocked)</h2><div class="panel">
      <div id="exp-msg" class="note" hidden></div>
      <div class="row"><label class="f">Level<select id="ex-scope"><option value="project">Whole project</option><option value="day">One shooting day</option><option value="camera">One camera</option></select></label>
      <label class="f">Which<select id="ex-ref"></select></label></div>
      <div class="row" id="ex-fields">${FIELDS.map(([k, l, t, ph]) => `<label class="f">${l}<input id="ex-${k}" type="${t === 'number' ? 'text' : t}" inputmode="${t === 'number' ? 'decimal' : 'text'}" placeholder="${ph}" size="${k === 'cards' || k === 'codec' ? 16 : 9}"></label>`).join('')}
        <label class="chk"><input type="checkbox" id="ex-timecode"> timecode expected</label><label class="chk"><input type="checkbox" id="ex-cfr"> constant frame rate expected</label>
        <label class="f">Separate sound recorder<select id="ex-sound_recorder"><option value="">Not set</option><option value="yes">Yes</option><option value="no">No</option></select></label></div>
      <div class="row"><button class="btn pri" id="ex-save" ${S.ro ? 'disabled' : ''}>Save for this level</button><button class="btn" id="ex-clear" ${S.ro ? 'disabled' : ''}>Clear this level</button></div>
      <div class="muted" id="ex-eff"></div></div>`;
    main.appendChild(host);
    const refs = { project: [[cur.id, cur.name]], day: det.days.map((d) => [d.id, `D${String(d.n).padStart(2, '0')} ${d.date}`]), camera: det.cameras.map((c) => [c.id, c.label + ' ' + (c.model || '')]) };
    let curMine = {};
    const load = async () => {
      const sc = $('#ex-scope').value; const opts = refs[sc] || [];
      const sel = $('#ex-ref'); const keep = sel.value;
      sel.innerHTML = opts.map(([id, n]) => `<option value="${id}">${esc(n)}</option>`).join('') || '<option value="">none yet</option>';
      if (keep && opts.some(([id]) => String(id) === keep)) sel.value = keep;
      if (!sel.value) { $('#ex-eff').textContent = 'Nothing at this level yet.'; return; }
      const j = await api(`/expect?scope=${sc}&id=${sel.value}`); const mine = j.set_here || {}; curMine = mine;
      FIELDS.forEach(([k]) => { const v = mine[k]; $('#ex-' + k).value = v == null ? '' : Array.isArray(v) ? v.join(', ') : v; });
      $('#ex-timecode').checked = !!mine.timecode; $('#ex-cfr').checked = !!mine.cfr;
      $('#ex-sound_recorder').value = mine.sound_recorder || ''; $('#ex-sound_recorder').disabled = sc === 'camera';      /* a recorder is a project / day fact, not a camera's */
      const e = j.effective || {}; const pr = j.predicted;
      $('#ex-eff').textContent = 'In force here (project, then day, then camera): ' + (Object.entries(e).map(([k, v]) => k + ' ' + (Array.isArray(v) ? v.join('/') : v)).join(' · ') || 'studio default 25 fps') + (pr && pr.gb_min ? ' · predicted ' + (+pr.gb_min).toFixed(2) + ' GB/min' : '');
    };
    $('#ex-scope').addEventListener('change', load); $('#ex-ref').addEventListener('change', load);
    $('#ex-save').addEventListener('click', async () => {
      const s = {}; FIELDS.forEach(([k]) => { const v = val($('#ex-' + k)); if (v) s[k] = v; });
      if ($('#ex-timecode').checked) s.timecode = true; if ($('#ex-cfr').checked) s.cfr = true;
      if (val($('#ex-sound_recorder'))) s.sound_recorder = val($('#ex-sound_recorder'));
      ['card_labels', 'counter'].forEach((k) => { if (curMine[k] != null && s[k] == null) s[k] = curMine[k]; });      /* saving the camera settings keeps the cards-expected list and the counter (they live at the same level; the server replaces the whole level) */
      try { await api('/expect', { scope: $('#ex-scope').value, id: +$('#ex-ref').value, settings: s }); say('exp-msg', 'Saved. New clips are checked against it.'); await load(); } catch (e) { say('exp-msg', e.message, true); }
    });
    $('#ex-clear').addEventListener('click', async () => {
      try { await api('/expect', { scope: $('#ex-scope').value, id: +$('#ex-ref').value, settings: {} }); say('exp-msg', 'Cleared at this level.'); await load(); } catch (e) { say('exp-msg', e.message, true); }
    });
    await load();
  }

  /* ---------- report furniture ---------- */
  async function reportPanel() {
    const cur = S.st && S.st.project;
    const f = await api('/report/furniture' + (cur ? '?project=' + cur.id : ''));
    const c = f.custom || { header: {}, layouts: {}, presets: {} };
    const host = document.createElement('div'); host.id = 'rep-host';
    const h = c.header || {};
    const chips = (cols) => cols.map((x) => `<span class="chip">${esc(x)}</span>`).join(' ');
    host.innerHTML = `<details class="rsetup" style="margin-top:24px"><summary style="cursor:pointer;min-height:36px"><h2 class="sec" style="display:inline;margin:0">Report setup: header, column layouts, presets</h2></summary><div class="panel"><div id="rp-msg" class="note" hidden></div>
      <b>Header</b> <span class="muted">(top of every report; logos are files on this Mac, nothing is bundled)</span>
      <div class="row"><label class="f">Production<input id="rh-production" size="24" value="${esc(h.production || '')}" placeholder="Project name" title="The project name is used when this is empty"></label><label class="f">Company<input id="rh-company" size="16" value="${esc(h.company == null ? '2T5 Film' : h.company)}"></label>
      <label class="f">Director<input id="rh-director" size="14" value="${esc(h.director || '')}"></label><label class="f">Producer<input id="rh-producer" size="14" value="${esc(h.producer || '')}"></label><label class="f">Contact<input id="rh-contact" size="22" value="${esc(h.contact || '')}"></label></div>
      <div class="row"><span class="muted">Production Info box (switch it on per report): </span>${(f.roles || []).filter(([k]) => k !== 'director' && k !== 'producer').map(([k, l]) => `<label class="f">${esc(l)}<input data-role="${esc(k)}" size="14" value="${esc(((h.roles || {})[k]) || '')}"></label>`).join('')}</div>
      <div class="lg-box"><b class="small">Logos</b>
        <div class="lg-drop" id="lg-drop" ${S.ro ? 'aria-disabled="true"' : ''}><span id="lg-hint">Drop a picture here (PNG, JPG or SVG, under 2 MB)</span><button type="button" class="btn" id="lg-pick" ${S.ro ? 'disabled' : ''}>Choose file</button><input type="file" id="lg-file" accept="image/png,image/jpeg,image/svg+xml,.png,.jpg,.jpeg,.svg" hidden aria-label="Choose a logo picture"></div>
        <div class="lg-msg"><div id="lg-note" class="note" role="status" hidden></div></div>
        <ul class="lg-list" id="lg-list"></ul></div>
      <div class="row"><button class="btn pri" id="rh-save" ${S.ro ? 'disabled' : ''}>Save header</button></div></div>
      <div class="panel"><b>Column layouts</b>
      <table><tr><th>Name</th><th>Columns, in order</th><th></th></tr>${Object.entries(f.layouts).map(([n, cols]) => `<tr><td>${esc(n)}${n in c.layouts ? '' : ' <span class="muted">built in</span>'}</td><td>${chips(cols)}</td><td>${n in c.layouts && !S.ro ? `<button class="btn" data-lay-rm="${esc(n)}">Remove</button> <button class="btn" data-lay-edit="${esc(n)}">Edit</button>` : ''}</td></tr>`).join('')}</table>
      <div class="row"><label class="f">Layout name<input id="ly-name" size="16" placeholder="My layout"></label></div>
      <div class="row" id="ly-pick">${(f.columns || []).map((x) => `<label class="chk"><input type="checkbox" data-col="${esc(x)}"> ${esc(x)}</label>`).join('')}</div>
      <div class="row"><span class="muted">Order:</span><span id="ly-order"></span></div>
      <div class="row"><button class="btn pri" id="ly-save" ${S.ro ? 'disabled' : ''}>Save layout</button></div></div>
      <div class="panel"><b>Presets</b> <span class="muted">(what gets built together; the automatic one runs for every finished card)</span>
      <table><tr><th>Name</th><th>Reports</th><th>Layout</th><th>Thumbnails</th><th>Formats</th><th></th></tr>${Object.entries(f.presets).map(([n, p]) => `<tr><td>${esc(n)}${n === f.auto ? ' <span class="chip ok">runs per card</span>' : ''}${n in c.presets ? '' : ' <span class="muted">built in</span>'}</td><td>${esc((p.kinds || []).join(', '))}</td><td>${esc(p.layout || '')}</td><td>${p.thumb_mode === 'p105090' ? '10 / 50 / 90 %' : 'first / poster / last'}</td><td>${esc((p.formats || []).join(', '))}</td><td>${n in c.presets && !S.ro ? `<button class="btn" data-pre-rm="${esc(n)}">Remove</button>` : ''}</td></tr>`).join('')}</table>
      <div class="row"><label class="f">Preset name<input id="pr-name" size="16" placeholder="My preset"></label>
      ${['card', 'thumbs', 'clips', 'contact', 'volume'].map((k) => `<label class="chk"><input type="checkbox" data-kind="${k}" ${k === 'thumbs' ? 'checked' : ''}> ${k}</label>`).join('')}
      <label class="f">Layout<select id="pr-layout">${Object.keys(f.layouts).map((n) => `<option>${esc(n)}</option>`).join('')}</select></label>
      <label class="f">Thumbnails<select id="pr-thumb"><option value="fpl">first / poster / last</option><option value="p105090">10 / 50 / 90 %</option></select></label>
      ${['html', 'pdf', 'csv'].map((k) => `<label class="chk"><input type="checkbox" data-fmt="${k}" ${k !== 'csv' ? 'checked' : ''}> ${k}</label>`).join('')}
      <button class="btn pri" id="pr-save" ${S.ro ? 'disabled' : ''}>Save preset</button></div>
      <div class="row"><label class="f">Run for every finished card<select id="pr-auto">${Object.keys(f.presets).map((n) => `<option ${n === f.auto ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label><button class="btn" id="pr-auto-save" ${S.ro ? 'disabled' : ''}>Use this one</button></div></div></details>`;
    $('#main').appendChild(host);
    let order = [];
    const paintOrder = () => { $('#ly-order').innerHTML = order.map((x, i) => `<span class="chip">${esc(x)} <button class="btn ghost" data-mv="${i}:-1" aria-label="Move earlier">&uarr;</button><button class="btn ghost" data-mv="${i}:1" aria-label="Move later">&darr;</button></span>`).join(' ') || '<span class="muted">tick the columns you want</span>'; };
    paintOrder();
    /* logos: the list lives on the server (the upload route stores the picture and lists it); this only paints it */
    let logos = (h.logos || []).slice();
    const paintLogos = () => { $('#lg-list').innerHTML = logos.map((p) => `<li><span class="mono" title="${esc(p)}">${esc(p.split('/').pop())}</span>${S.ro ? '' : `<button type="button" class="btn" data-lg-off="${esc(p)}">Remove</button>`}</li>`).join('') || '<li class="muted">No logo yet: reports show the title only.</li>'; };
    paintLogos();
    const lgSay = (t, bad) => { const n = $('#lg-note'); n.hidden = !t; n.className = 'note ' + (bad ? 'bad' : 'ok'); n.textContent = t || ''; };
    const lgSend = async (file) => {
      if (!file) return;
      if (!/\.(png|jpe?g|svg)$/i.test(file.name) && !/^image\/(png|jpeg|svg\+xml)$/.test(file.type)) return lgSay('Only PNG, JPG or SVG pictures can be used as a logo.', true);
      if (file.size > 1999999) return lgSay('That picture is ' + (file.size / 1e6).toFixed(1) + ' MB: use one under 2 MB.', true);
      try {
        const data = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1] || ''); r.onerror = () => no(new Error('The picture could not be read.')); r.readAsDataURL(file); });
        const j = await api('/report/logo', { name: file.name, data });
        logos = j.logos.map((x) => x.path); paintLogos(); lgSay('Added ' + file.name + '. It is on every report built from now on.');
      } catch (e) { lgSay(e.message, true); }
    };
    if (!S.ro) {
      $('#lg-pick').addEventListener('click', () => $('#lg-file').click());                       /* the page opens the chooser only when the person clicks; tests set the file on the input directly */
      $('#lg-file').addEventListener('change', async (e) => { const f = e.target.files[0]; e.target.value = ''; await lgSend(f); });
      const dz = $('#lg-drop');
      ['dragenter', 'dragover'].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add('over'); }));
      ['dragleave', 'drop'].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.remove('over'); }));
      dz.addEventListener('drop', async (e) => { const f = e.dataTransfer && e.dataTransfer.files[0]; await lgSend(f); });
    }
    const save = async (setting, value, ok) => { try { await api('/settings', { [setting]: value }); say('rp-msg', ok); await show('reports'); } catch (e) { say('rp-msg', e.message, true); } };
    host.addEventListener('change', (e) => { const c1 = e.target.dataset && e.target.dataset.col; if (c1) { order = e.target.checked ? order.concat(c1) : order.filter((x) => x !== c1); paintOrder(); } });
    host.addEventListener('click', async (e) => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.mv) { const [i, d] = b.dataset.mv.split(':').map(Number); const j = i + d; if (j >= 0 && j < order.length) { [order[i], order[j]] = [order[j], order[i]]; paintOrder(); } return; }
      if (b.dataset.lgOff) { try { const j = await api('/report/logo/drop', { path: b.dataset.lgOff }); logos = j.logos.map((x) => x.path); paintLogos(); lgSay('Removed from the list. The picture file stays in the app data folder.'); } catch (err) { lgSay(err.message, true); } return; }
      if (b.id === 'rh-save') { return save('report_header', { production: val($('#rh-production')), company: val($('#rh-company')), director: val($('#rh-director')), producer: val($('#rh-producer')), contact: val($('#rh-contact')), logos,
        roles: Object.assign({ director: val($('#rh-director')), producer: val($('#rh-producer')) }, ...[...host.querySelectorAll('[data-role]')].map((i) => ({ [i.dataset.role]: i.value.trim() }))) }, 'Header saved: it is on every report built from now on.'); }
      if (b.id === 'ly-save') { const n = val($('#ly-name')); if (!n || !order.length) return say('rp-msg', 'Give the layout a name and tick at least one column.', true); return save('report_layouts', { ...c.layouts, [n]: order.slice() }, 'Layout saved.'); }
      if (b.dataset.layRm) { const o = { ...c.layouts }; delete o[b.dataset.layRm]; return save('report_layouts', o, 'Layout removed (reports already built are untouched).'); }
      if (b.dataset.layEdit) { const n = b.dataset.layEdit; $('#ly-name').value = n; order = (c.layouts[n] || []).slice(); $$('[data-col]', host).forEach((x) => { x.checked = order.includes(x.dataset.col); }); paintOrder(); return; }
      if (b.id === 'pr-save') {
        const n = val($('#pr-name')); const kinds = $$('[data-kind]', host).filter((x) => x.checked).map((x) => x.dataset.kind); const formats = $$('[data-fmt]', host).filter((x) => x.checked).map((x) => x.dataset.fmt);
        if (!n || !kinds.length || !formats.length) return say('rp-msg', 'A preset needs a name, at least one report and one format.', true);
        return save('report_presets', { ...c.presets, [n]: { kinds, layout: $('#pr-layout').value, thumb_mode: $('#pr-thumb').value, formats } }, 'Preset saved.');
      }
      if (b.dataset.preRm) { const o = { ...c.presets }; delete o[b.dataset.preRm]; return save('report_presets', o, 'Preset removed.'); }
      if (b.id === 'pr-auto-save') return save('report_preset', $('#pr-auto').value, 'Every finished card now gets: ' + $('#pr-auto').value + '.');
    });
  }

  if (typeof VIEWS !== 'undefined') {
    const s0 = VIEWS.setup, r0 = VIEWS.reports;
    VIEWS.setup = async () => { await s0(); await expectedPanel().catch((e) => { const n = document.createElement('div'); n.className = 'note'; n.textContent = e.message; $('#main').appendChild(n); }); };
    VIEWS.reports = async () => { await r0(); await reportPanel().catch((e) => { const n = document.createElement('div'); n.className = 'note'; n.textContent = e.message; $('#main').appendChild(n); }); };
  }
})();
