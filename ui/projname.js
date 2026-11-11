/* PROJECT NAME CHECK. A name he types is never refused for not being in house style. Before a project is created the form asks
   GET /api/project/name-check?name=...; the answer is one of
     house style        -> create it as typed
     usable, not house  -> ONE in-page line with the auto-formatted version and two buttons: "Use <formatted>" and "Keep my name" (both create at once)
     unusable folder    -> the reason and ONE button with the fixed name
   Every create form (Setup, the card tile) uses this; each gives its own scope id and a callback that creates the project with the chosen name. */
(function () {
  'use strict';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const on = {};                                                         /* scope -> function(name) that creates the project */
  async function check(name) {
    const nm = String(name || '').trim();
    if (!nm) return { name: '', ok: false, empty: true, error: 'Type a project name first.' };
    try {
      const r = await fetch('/api/project/name-check?name=' + encodeURIComponent(nm), { cache: 'no-store' });
      if (!r.ok) throw new Error(r.statusText);
      return await r.json();
    } catch (e) { return { name: nm, ok: true, house: true, formatted: nm, offline: true }; }      /* an older server: the create call itself decides */
  }
  function lineHtml(scope, a) {
    if (!a) return '';
    if (!a.ok) {
      const fix = a.fix || a.formatted || '';
      return `<div class="pn-ask note bad" data-pn-scope="${esc(scope)}" role="alert"><span>${esc(a.error)}</span>${fix ? ` <button type="button" class="btn pri" data-pn="use" data-v="${esc(fix)}">Use ${esc(fix)}</button>` : ''}</div>`;
    }
    return `<div class="pn-ask note" data-pn-scope="${esc(scope)}" role="status"><span>${esc(a.name)} is not in the house format (YYYY-MM-CLIENT-DESCRIPTION, upper case).</span> <button type="button" class="btn pri" data-pn="use" data-v="${esc(a.formatted)}">Use ${esc(a.formatted)}</button><button type="button" class="btn" data-pn="keep" data-v="${esc(a.name)}">Keep my name</button></div>`;
  }
  function clear(scope) { document.querySelectorAll(`.pn-ask[data-pn-scope="${scope}"]`).forEach((n) => n.remove()); }
  /* DOM line for a form that is not redrawn (Setup): placed under the row that holds the input */
  function show(scope, input, a) {
    clear(scope);
    const row = input && (input.closest('.row') || input.parentElement); if (!row) return;
    row.insertAdjacentHTML('afterend', lineHtml(scope, a));
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('button[data-pn]'); if (!b) return;
    const sc = b.closest('[data-pn-scope]'); if (!sc || !on[sc.dataset.pnScope]) return;
    e.preventDefault(); const scope = sc.dataset.pnScope, par = sc.parentElement; clear(scope); on[scope](b.dataset.v, par);
  });
  document.addEventListener('input', (e) => { if (e.target && e.target.id === 'np') clear('setup'); });
  window.DITProjName = { check, lineHtml, show, clear, on };
})();
