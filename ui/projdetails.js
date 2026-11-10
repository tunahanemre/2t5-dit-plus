'use strict';
/* PROJECT DETAILS (2026-11-10; request: more production fields).
   Setup -> Project: an "Edit details" area for the active project and a "More details" area in the new-project row. Every field is optional; they are saved on the project row (replicated to the
   other Mac), printed in the header of every report and, for the DIT name and the location, written into the ASC MHL creator info.
   Editable at any time (never blocked by a running copy), no modal: both areas are <details> that expand in place and keep their size (no layout jump).
   The cameras are NOT duplicated here: they stay in Setup -> Cameras (a link scrolls to them). Last-used company, DIT and DOP come from GET /api/project/defaults as plain values.
   Uses $, $$, esc, api, toast, poll, S (app.js). Hooks: window.DITProjDetails.read() is called by app.js when "Create and use" is pressed. */
(() => {
  const FIELDS = [['company', 'Production company'], ['client', 'Client'], ['producer', 'Producer'], ['director', 'Director'], ['dop', 'DOP'], ['dit', 'DIT'], ['first_ac', '1st AC / camera assistant'], ['location', 'Location']];
  let defaults = null, busy = false;
  const keep = { open: {}, draft: { pe: {}, pn: {} } };      /* the page repaints Setup when the state changes: what is open and what was typed (not saved yet) survives it */
  const grid = (prefix, vals, skip) => `<div class="pd-grid" data-pd-grid="${prefix}">${FIELDS.filter(([k]) => !(skip || []).includes(k)).map(([k, l]) => `<label class="f">${l}<input id="${prefix}-${k}" data-pd="${k}" value="${esc(vals[k] || '')}" maxlength="200" autocomplete="off"></label>`).join('')}
    <label class="f pd-wide">Notes<textarea id="${prefix}-notes" data-pd="notes" rows="2" maxlength="2000">${esc(vals.notes || '')}</textarea></label></div>`;
  const summary = (d) => FIELDS.concat([['notes', 'Notes']]).filter(([k]) => d && d[k]).map(([k, l]) => l + ': ' + String(d[k]).split('\n')[0]).join(' · ');
  function editBlock() {
    const p = S.st && S.st.project, d = (S.proj && S.proj.details) || {};
    if (!p) return '';
    const dis = S.ro ? 'disabled' : '';
    const sum = summary(d);
    return `<details class="sec2 pd" id="pj-details" data-pid="${p.id}"${keep.open.pe ? ' open' : ''}><summary>Edit details of ${esc(p.name)}<span class="muted small pd-sum"> ${sum ? '· ' + esc(sum.length > 90 ? sum.slice(0, 90) + '...' : sum) : '· nothing filled in yet'}</span></summary>
      ${grid('pe', { ...d, ...keep.draft.pe })}
      <div class="row pd-foot"><button type="button" class="btn pri" data-pd-save ${dis}>Save details</button><span class="muted small" data-pd-msg role="status"></span>
      <span class="muted small pd-cams">Cameras are kept in the camera list: <a href="#" data-pd-cams>go to Cameras</a>.</span></div></details>`;
  }
  function createBlock() {
    const d = defaults || {};
    return `<details class="sec2 pd" id="np-more"${keep.open.pn ? ' open' : ''}><summary>More details <span class="muted small">(production company, producer, director, DOP, DIT ... all optional)</span></summary>
      ${grid('pn', { company: d.company, dit: d.dit, dop: d.dop, ...keep.draft.pn }, ['client'])}</details>`;
  }
  function read(prefix) {
    const out = {}; const g = $(`[data-pd-grid="${prefix || 'pn'}"]`);
    if (!g) return undefined;
    $$('[data-pd]', g).forEach((i) => { out[i.dataset.pd] = i.value; });
    return out;
  }
  async function loadDefaults() { if (defaults) return; try { defaults = await api('/project/defaults'); } catch (e) { defaults = {}; } }
  async function enhance() {
    const main = $('#main'); if (!main) return;
    const np = $('#np', main); if (!np || $('#np-more', main) || S.view !== 'setup') return;
    await loadDefaults();
    if (!$('#np', main) || $('#np-more', main)) return;
    const row = np.closest('.row'), panel = row && row.parentElement; if (!panel) return;
    row.insertAdjacentHTML('afterend', createBlock());
    const first = panel.querySelector('.row');
    if (!$('#pj-details', main) && S.st && S.st.project) {
      const anchor = $('#pj-earlier', main) || first;
      if (anchor) anchor.insertAdjacentHTML('afterend', editBlock());
    }
  }
  async function save() {
    const box = $('#pj-details'); if (!box || busy) return;
    busy = true; const msg = $('[data-pd-msg]', box); if (msg) msg.textContent = '';
    try {
      const body = read('pe');
      const r = await api('/project/' + box.dataset.pid + '/details', body);
      if (S.proj) S.proj.details = r.details;
      if (msg) msg.textContent = 'Saved. They print in the header of every report.';
      const sm = $('.pd-sum', box); if (sm) { const t = summary(r.details); sm.textContent = ' ' + (t ? '· ' + (t.length > 90 ? t.slice(0, 90) + '...' : t) : '· nothing filled in yet'); }
      keep.draft.pe = {}; defaults = null; await poll();
      await loadDefaults();                                    /* the new-project area on this page picks up the last company / DIT / DOP, unless something was typed there */
      for (const k of ['company', 'dit', 'dop']) { const i = $('#pn-' + k); if (i && !i.value && !(keep.draft.pn || {})[k]) i.value = (defaults || {})[k] || ''; }
    } catch (e) { if (msg) msg.textContent = e.message || 'The details were not saved.'; }
    busy = false;
  }
  document.addEventListener('toggle', (e) => { const t = e.target; if (t && t.id === 'pj-details') keep.open.pe = t.open; if (t && t.id === 'np-more') keep.open.pn = t.open; if (t && t.dataset && t.dataset.pdOpen) keep.open[t.dataset.pdOpen] = t.open; }, true);
  document.addEventListener('input', (e) => {
    const i = e.target; if (!i || !i.dataset || !i.dataset.pd) return;
    const g = i.closest('[data-pd-grid]'); if (g) (keep.draft[g.dataset.pdGrid] = keep.draft[g.dataset.pdGrid] || {})[i.dataset.pd] = i.value;
  });
  document.addEventListener('click', (ev) => {
    const b = ev.target.closest && ev.target.closest('[data-pd-save],[data-pd-cams]'); if (!b) return;
    ev.preventDefault();
    if (b.hasAttribute('data-pd-save')) save();
    else { const h = [...$$('h2.sec')].find((x) => /^Cameras/.test(x.textContent)); if (h) h.scrollIntoView({ block: 'start' }); }
  });
  let t = null;
  new MutationObserver(() => { if (t) cancelAnimationFrame(t); t = requestAnimationFrame(() => { enhance().catch(() => {}); }); }).observe(document.body, { childList: true, subtree: true });
  const clearDraft = (prefix) => { delete keep.draft[prefix]; delete keep.open[prefix]; };
  window.DITProjDetails = { read, enhance, FIELDS, grid, loadDefaults, defaults: () => defaults || {}, keep, clearDraft };
})();
