'use strict';
/* CAMERA MODEL PICKER.
   A searchable combobox over the app's ONE built-in camera list (GET /api/camera-catalogue = dit/cameras.py CATALOGUE, the same rows Setup's "Camera models (built in)" shows).
   Markup (app.js resolveForm): <span class="mp" data-mp><input role="combobox" data-mp-input ...><ul role="listbox" hidden></ul></span>.
   Typing filters (every word must appear in brand + model); the list is grouped by brand and OVERLAYS the page (position:absolute, no layout change). Arrow keys, Enter, Esc, Tab.
   FREE TEXT STILL WORKS: whatever is typed stays as the model when nothing is picked (never blocks him). Picking stores the catalogue id on the input (dataset.modelId) next to the label
   it was picked with (dataset.modelLabel); DITModelPick.read(input) returns {model_id, brand, model} and drops the id again as soon as the text no longer equals the picked label. */
(() => {
  let cat = null, loading = null;
  const load = () => cat ? Promise.resolve(cat) : (loading = loading || api('/camera-catalogue').then((r) => (cat = r.models || []), () => (loading = null, [])));
  const label = (m) => m.brand + ' ' + m.model;
  const words = (s) => String(s || '').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  const hay = (m) => (label(m) + ' ' + m.id).toLowerCase();
  const parts = (wrap) => ({ input: wrap.querySelector('[data-mp-input]'), list: wrap.querySelector('[role="listbox"]'), say: wrap.querySelector('.mp-say') });
  function matches(q) {
    const w = words(q);
    const byWord = (m) => { const ws = words(label(m)); return w.every((x) => ws.some((t) => t.startsWith(x))); };      /* "fx" = words that START with fx (FX3, FX6), not "gfx" */
    let rows = (cat || []).filter(byWord);
    if (!rows.length) rows = (cat || []).filter((m) => w.every((x) => hay(m).includes(x)));
    const gen = (m) => /\bfamily\b/i.test(m.model) ? 1 : 0;          /* the older whole-family rows go last in their brand */
    rows.sort((a, b) => a.brand.localeCompare(b.brand) || gen(a) - gen(b) || a.model.localeCompare(b.model, undefined, { numeric: true }));
    return rows;
  }
  function close(wrap) {
    const { input, list } = parts(wrap); list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant');
    list.querySelectorAll('[aria-selected="true"]').forEach((o) => o.removeAttribute('aria-selected'));
  }
  const options = (wrap) => [...wrap.querySelectorAll('[role="option"]')];
  function active(wrap, i, scroll = true) {
    const { input } = parts(wrap), o = options(wrap);
    o.forEach((x) => x.removeAttribute('aria-selected'));
    if (i < 0 || i >= o.length) { input.removeAttribute('aria-activedescendant'); return; }
    o[i].setAttribute('aria-selected', 'true'); input.setAttribute('aria-activedescendant', o[i].id);
    if (scroll) o[i].scrollIntoView({ block: 'nearest' });
  }
  async function open(wrap) {
    const { input, list, say } = parts(wrap);
    await load();
    const rows = matches(input.dataset.modelId && input.value === input.dataset.modelLabel ? '' : input.value);
    let g = '', html = '';
    rows.forEach((m, i) => {
      if (m.brand !== g) { g = m.brand; html += `<li role="presentation" class="mp-g">${esc(g)}</li>`; }
      html += `<li role="option" id="${input.id}-o${i}" data-id="${esc(m.id)}" data-i="${i}">${esc(m.model)}</li>`;
    });
    list.innerHTML = html || '<li role="presentation" class="mp-none">Not in the list. What you type is kept as the model.</li>';
    list.hidden = false; input.setAttribute('aria-expanded', 'true');
    say.textContent = rows.length ? rows.length + (rows.length === 1 ? ' camera' : ' cameras') + ' listed. Use the arrow keys, Enter to choose.' : 'No camera in the list matches. Your text is kept.';
    active(wrap, -1);
  }
  function pick(wrap, id) {
    const m = (cat || []).find((x) => x.id === id); if (!m) return;
    const { input } = parts(wrap);
    input.value = label(m); input.dataset.modelId = m.id; input.dataset.modelLabel = input.value; input.dataset.brand = m.brand; input.dataset.model = m.model;
    close(wrap); input.focus();
  }
  const wrapOf = (el) => el && el.closest && el.closest('[data-mp]');
  document.addEventListener('input', (e) => {
    const w = wrapOf(e.target); if (!w || !e.target.matches('[data-mp-input]')) return;
    const i = e.target; if (i.dataset.modelId && i.value !== i.dataset.modelLabel) { delete i.dataset.modelId; delete i.dataset.modelLabel; delete i.dataset.brand; delete i.dataset.model; }
    open(w);
  });
  document.addEventListener('focusin', (e) => { const w = wrapOf(e.target); if (w && e.target.matches('[data-mp-input]')) load(); });
  document.addEventListener('click', (e) => {
    const w = wrapOf(e.target);
    document.querySelectorAll('[data-mp]').forEach((x) => { if (x !== w) close(x); });
    if (w && e.target.matches('[data-mp-input]') && parts(w).list.hidden) open(w);
  });
  document.addEventListener('mousedown', (e) => {          // choose on mousedown so the input keeps focus (no blur-close race)
    const o = e.target.closest && e.target.closest('[data-mp] [role="option"]'); if (!o) return;
    e.preventDefault(); pick(wrapOf(o), o.dataset.id);
  });
  document.addEventListener('keydown', (e) => {
    const w = wrapOf(e.target); if (!w || !e.target.matches('[data-mp-input]')) return;
    const { list, input } = parts(w), o = options(w), cur = o.findIndex((x) => x.getAttribute('aria-selected') === 'true'), isOpen = !list.hidden;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!isOpen) { open(w).then(() => { const n = options(w).length; if (n) active(w, e.key === 'ArrowDown' ? 0 : n - 1); }); return; }
      if (!o.length) return;
      active(w, e.key === 'ArrowDown' ? (cur + 1) % o.length : (cur <= 0 ? o.length - 1 : cur - 1));
    } else if (e.key === 'Home' && isOpen && o.length && cur >= 0) { e.preventDefault(); active(w, 0); }
    else if (e.key === 'End' && isOpen && o.length && cur >= 0) { e.preventDefault(); active(w, o.length - 1); }
    else if (e.key === 'Enter' && isOpen && cur >= 0) { e.preventDefault(); pick(w, o[cur].dataset.id); }
    else if (e.key === 'Escape' && isOpen) { e.preventDefault(); e.stopPropagation(); close(w); }
    else if (e.key === 'Tab') close(w);
  }, true);
  window.DITModelPick = {
    read(input) {
      const text = (input && input.value || '').trim();
      if (input && input.dataset.modelId && input.value === input.dataset.modelLabel) return { model_id: input.dataset.modelId, brand: input.dataset.brand || '', model: input.dataset.model || text };
      return { model_id: null, brand: '', model: text };
    },
    nextName(cams) {          // the next free "Cam A", "Cam B" ... for the Camera name placeholder (a hint only, nothing is filled in)
      const used = new Set((cams || []).map((c) => String(c.label || '').trim().toLowerCase()));
      for (let i = 0; i < 26; i++) { const n = 'Cam ' + String.fromCharCode(65 + i); if (!used.has(n.toLowerCase())) return n; }
      return 'Cam A';
    },
    models: load,
  };
})();
