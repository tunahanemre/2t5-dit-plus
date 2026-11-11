'use strict';
/* PROJECT SWITCHER. The header pill (#proj, drawn by app.js with the active project's name, or "No project") opens a small menu
   under it: every project newest first, the active one checked (menuitemradio), then "New project..." (menuitem) which goes to Setup and focuses the create row. Picking one calls the existing
   POST /api/project/active {id} (the same call as Setup's project buttons). Same pattern as the theme menu (theme.js): the menu is a fixed-position overlay on <body> (no scrim, nothing in the
   page moves), Esc / outside click / Tab close it, arrows + Home/End move, focus returns to the pill. Uses api, act, show, esc, S (app.js). */
(() => {
  let menu = null, seq = 0;
  const btn = () => document.getElementById('proj');
  const CK = '<svg class="ck" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  function close(focus) {
    if (!menu) return; menu.remove(); menu = null;
    const b = btn(); if (b) { b.setAttribute('aria-expanded', 'false'); if (focus) b.focus(); }
  }
  function place() {
    const b = btn(); if (!menu || !b) return; const r = b.getBoundingClientRect();
    menu.style.position = 'fixed'; menu.style.top = (r.bottom + 4) + 'px';
    menu.style.minWidth = Math.max(220, Math.min(r.width, innerWidth - 16)) + 'px'; menu.style.maxWidth = (innerWidth - 16) + 'px';
    menu.style.left = Math.max(8, Math.min(innerWidth - menu.offsetWidth - 8, r.left)) + 'px';
  }
  async function open() {
    const b = btn(); if (!b || menu) return; const me = ++seq;
    let list = [];
    try { list = ((await api('/projects')).projects || []).filter((p) => !p.deleted_at && !p.deleted); } catch (e) { list = []; }
    if (me !== seq || menu) return;
    const cur = S.st && S.st.project ? S.st.project.id : null;
    list.sort((a, b2) => String(b2.name).localeCompare(String(a.name)));      /* names start YYYY-MM, so newest first */
    menu = document.createElement('div'); menu.className = 'menu pjmenu'; menu.id = 'pjmenu'; menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'Switch project');
    menu.innerHTML = list.map((p) => `<button type="button" role="menuitemradio" data-pj="${p.id}" aria-checked="${p.id === cur}" tabindex="${p.id === cur ? 0 : -1}"><span class="pj-n">${esc(p.name)}</span>${p.id === cur ? CK : ''}</button>`).join('')
      + `${list.length ? '<hr role="separator">' : ''}<button type="button" role="menuitem" data-pj-new tabindex="${list.length && cur != null ? -1 : 0}"><span class="pj-n">New project…</span></button>`;
    document.body.appendChild(menu); place(); b.setAttribute('aria-expanded', 'true');
    (menu.querySelector('[aria-checked=true]') || menu.querySelector('button')).focus();
  }
  async function pick(id) {
    close(true);
    if (S.st && S.st.project && S.st.project.id === id) return;
    const r = await act('/project/active', { id }, 'Project switched');
    if (!r) return;
    try { if (typeof poll === 'function') await poll(); } catch (e) {}
    S.sig && S.sig.clear && S.sig.clear();
    show(document.body.dataset.view || 'offload');
  }
  async function newProject() {
    close(false);
    await show('project');
    for (let i = 0; i < 30 && !document.getElementById('np'); i++) await new Promise((r) => setTimeout(r, 100));
    const f = document.getElementById('np'); if (f) { f.scrollIntoView({ block: 'center' }); f.focus(); }
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('#proj');
    if (b) {
      e.preventDefault();
      const goName = e.detail > 0 && e.target.closest && e.target.closest('[data-pj-go]');
      if (goName) { close(false); show('project'); return; }
      menu ? close(true) : open();
      return;
    }
    const it = e.target.closest && e.target.closest('#pjmenu button');
    if (it) { if (it.dataset.pj) pick(+it.dataset.pj); else newProject(); return; }
    if (menu) close(false);
  });
  document.addEventListener('keydown', (e) => {
    if (!menu) { if (e.key === 'ArrowDown' && document.activeElement === btn()) { e.preventDefault(); open(); } return; }
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); return; }
    if (e.key === 'Tab') { close(false); return; }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
    e.preventDefault(); const bs = [...menu.querySelectorAll('button')], i = bs.indexOf(document.activeElement);
    const n = e.key === 'Home' ? 0 : e.key === 'End' ? bs.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : bs.length - 1)) % bs.length; bs[n].focus();
  }, true);
  window.addEventListener('resize', () => { if (menu) place(); });
  window.DITProjSwitch = { open, close: () => close(false), isOpen: () => !!menu };
})();
