'use strict';
/* FORM KEEP (fix/form-read-at-click; Add camera said "Type a camera name first" with Cam A and GoPro HERO8 Black typed).
   One rule for every form in this app: what he typed is never lost to a redraw. A page, a tile or a panel that is drawn again (a tab revalidation, a poll that changed the tile, an
   optimistic paint) makes NEW fields. DITKeep.snap(root) remembers every field that was typed in (text, number, textarea, select) by its id / name; DITKeep.restore(root, snap) puts
   those values back into the same fields of the new drawing, but only into a field nobody has filled since (a field that already holds something else is left alone), and the cursor
   goes back too. The other half of the rule is in the handlers: they read every value in the click, before the first await (tests/lint_form_reads.py enforces it).
   After a SUCCESSFUL submit a handler empties its own fields before the next redraw (DITKeep.clear), so a created thing does not come back as typed text.
   No dependencies; every caller tests window.DITKeep first. */
(() => {
  const SKIP = new Set(['checkbox', 'radio', 'hidden', 'file', 'button', 'submit', 'reset', 'range', 'color', 'image']);
  const keyOf = (f) => (f.id ? '#' + f.id : f.name && !SKIP.has(f.type) ? '[name="' + f.name + '"]' : f.dataset && f.dataset.rdRole ? '[data-rd-role="' + f.dataset.rdRole + '"]' : null);
  const fieldsOf = (root) => (root ? [...root.querySelectorAll('input,textarea,select')].filter((f) => !SKIP.has(f.type)) : []);
  const defSel = (f) => { const i = [...f.options].findIndex((o) => o.defaultSelected); return i < 0 ? 0 : i; };
  const dirty = (f) => (f.tagName === 'SELECT' ? f.selectedIndex !== defSel(f) : f.value !== f.defaultValue);
  const find = (root, key) => { try { return root.querySelector(key[0] === '#' ? '#' + CSS.escape(key.slice(1)) : key); } catch (e) { return null; } };

  function snap(root) {
    const m = new Map(); if (!root) return m;
    for (const f of fieldsOf(root)) {
      const k = keyOf(f); if (!k || m.has(k) || f.value === '' || !dirty(f)) continue;
      const focus = f === document.activeElement;
      m.set(k, { v: f.value, sel: focus && typeof f.selectionStart === 'number' ? [f.selectionStart, f.selectionEnd] : null, focus });
    }
    return m;
  }
  function restore(root, m) {
    if (!root || !m || !m.size) return 0; let n = 0;
    for (const [k, o] of m) {
      const f = find(root, k); if (!f || dirty(f)) continue;                                  /* gone, or already holds something he or the new drawing put there */
      if (f.tagName === 'SELECT') { if (![...f.options].some((x) => x.value === o.v)) continue; }
      f.value = o.v; n++;
      if (o.focus) { try { f.focus({ preventScroll: true }); if (o.sel && f.setSelectionRange) f.setSelectionRange(o.sel[0], o.sel[1]); } catch (e) { /* not selectable */ } }
    }
    return n;
  }
  /* empty the typed fields of one form after a successful submit: ids or elements; selects go back to their first option */
  function clear(...what) {
    for (const w of what) {
      const f = typeof w === 'string' ? document.getElementById(w.replace(/^#/, '')) : w; if (!f) continue;
      if (f.tagName === 'SELECT') f.selectedIndex = defSel(f); else if (!SKIP.has(f.type)) f.value = f.defaultValue;       /* back to what the page drew: empty, or its own default (GB per day 200) */
    }
  }
  window.DITKeep = { snap, restore, clear, dirty };
})();
