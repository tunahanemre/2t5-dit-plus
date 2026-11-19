'use strict';
/* UI2 SHELL (feature/ui2-shell). Classic script, loaded after every other page script (index.html).
   - the Sync tab's second page: "Match" (the clip library in its Match view; the Clips tab no longer offers it)
   - the phone's bottom bar: five slots (Offload, Clips, Dailies, Sync, More) and a More sheet with the other four tabs; the sheet floats over the page, nothing moves
   - collapsible groups: every section heading (h2.sec) gets a chevron; collapse / expand is the viewer's own action, remembered per viewer in this browser (localStorage 'dit-collapsed')
   Uses $, $$, S, show, VIEWS, TABOF (app.js). Nothing here polls or writes to the server. */
(() => {
  const lsGet = (k, d) => { try { const v = localStorage.getItem(k); return v == null ? d : v; } catch (e) { return d; } };
  const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };

  /* ---------- Sync > Match, Clips without Match ---------- */
  if (typeof VIEWS !== 'undefined' && VIEWS.library) {
    const lib0 = VIEWS.library;
    VIEWS.library = async () => { if (lsGet('dit-libkind', 'all') === 'match') lsSet('dit-libkind', 'all'); await lib0(); };
    VIEWS.match = async () => { lsSet('dit-libkind', 'match'); await lib0(); };
  }

  /* ---------- phone: the More sheet ---------- */
  const more = document.getElementById('tab-more'), sheet = document.getElementById('msheet');
  function buildSheet() {
    sheet.innerHTML = $$('.tab[data-ov]').map((t) => `<button type="button" class="ms-i" role="menuitem" data-go="${t.dataset.v}">${t.querySelector('.ic').outerHTML}<span>${t.querySelector('.tl').textContent}</span></button>`).join('');
  }
  function sheetOpen(o) {
    if (!more || !sheet) return;
    if (o) buildSheet();
    sheet.hidden = !o; more.setAttribute('aria-expanded', String(!!o));
    /* a bottom sheet on a phone (kit sheet.js): scrim, focus trap + inert behind it, Esc and swipe-down close, focus back to More (DIT-CTL-04) */
    const phone = matchMedia('(max-width:760px)').matches;
    let sc = document.getElementById('msc');
    if (o && phone) {
      if (!sc) { sc = document.createElement('div'); sc.id = 'msc'; sc.className = 'msc'; document.body.appendChild(sc); sc.addEventListener('click', () => sheetOpen(false)); }
      sc.hidden = false;
      if (window.KitSheet && !sheet._trap) sheet._trap = KitSheet.trap(sheet, { onClose: () => sheetOpen(false), opener: more, label: 'More' });
    } else {
      if (sc) sc.hidden = true;
      if (sheet._trap) { const t = sheet._trap; sheet._trap = null; t.release(); }
    }
    if (o) { const cur = sheet.querySelector(`[data-go="${(window.TABOF && TABOF[S.view]) || ''}"]`); (cur || sheet.firstElementChild).focus(); }
  }
  /* swipe down on the sheet past 70 px closes it */
  (() => { let y0 = null; sheet.addEventListener('touchstart', (e) => { y0 = e.touches[0].clientY; }, { passive: true });
    sheet.addEventListener('touchend', (e) => { if (y0 != null && e.changedTouches[0].clientY - y0 > 70) sheetOpen(false); y0 = null; }, { passive: true }); })();
  if (more) {
    more.addEventListener('click', (e) => { e.stopPropagation(); sheetOpen(sheet.hidden); });
    sheet.addEventListener('click', () => { sheetOpen(false); });
    document.addEventListener('mousedown', (e) => { if (!sheet.hidden && !e.target.closest('#msheet,#tab-more')) sheetOpen(false); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !sheet.hidden) { sheetOpen(false); more.focus(); } });
    sheet.addEventListener('keydown', (e) => {
      if (!['ArrowUp', 'ArrowDown'].includes(e.key)) return; e.preventDefault();
      const it = $$('.ms-i', sheet), i = it.indexOf(document.activeElement); it[(i + (e.key === 'ArrowDown' ? 1 : it.length - 1)) % it.length].focus();
    });
  }
  /* More is "selected" while one of the four tabs behind it is the page */
  document.addEventListener('dit-view', (e) => {
    if (!more) return;
    const ov = $$('.tab[data-ov]').some((t) => t.dataset.v === e.detail.tab); more.setAttribute('aria-selected', String(ov));
    if (sheet && !sheet.hidden) sheetOpen(false); more.setAttribute('aria-expanded', 'false');
  });

  /* ---------- collapsible groups ---------- */
  let ST = {}; try { ST = JSON.parse(lsGet('dit-collapsed', '{}')) || {}; } catch (e) { ST = {}; }
  const saveSt = () => lsSet('dit-collapsed', JSON.stringify(ST));
  const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
  const CHEV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';
  let busy = false;
  /* the key is the heading's STABLE words: a data-sec wins; otherwise the text without a "(12)" count, without digits and without a " · project name" tail, so a changing count or name never re-opens a collapsed section */
  const stable = (h) => h.dataset.sec || h.textContent.replace(/\s*·.*$/, '').replace(/\([^)]*\)/g, '').replace(/[0-9]+/g, '');
  const keyOf = (h) => (document.body.dataset.view || (typeof S !== 'undefined' && S.view) || '') + '/' + slug(stable(h));
  /* the nodes a heading owns: its section (when sections.js wrapped it) or, on the other pages, the siblings up to the next heading */
  function owned(h) {
    if (h.parentElement && h.parentElement.classList.contains('sx')) return null;
    const out = []; let n = h.nextElementSibling; while (n && !n.matches('h2.sec') && !n.classList.contains('secbar')) { out.push(n); n = n.nextElementSibling; } return out;
  }
  function decorate() {
    if (busy) return; busy = true;
    try {
      const m = document.getElementById('main'); if (!m) return;
      $$('h2.sec', m).forEach((h) => {
        if (h.closest('.dlg, .drw, summary')) return;          /* a heading inside a <details> summary has the summary's own single chevron (no second toggle) */
        let t = h.querySelector(':scope > .cl-t');
        if (!t) {
          t = document.createElement('button'); t.type = 'button'; t.className = 'cl-t'; t.innerHTML = CHEV;
          const g = h.querySelector(':scope > .sgrip'); if (g) g.insertAdjacentElement('afterend', t); else h.insertAdjacentElement('afterbegin', t);
        }
        const name = stable(h).replace(/\s+/g, ' ').trim(), col = !!ST[keyOf(h)];
        t.setAttribute('aria-expanded', String(!col)); t.setAttribute('aria-label', (col ? 'Show ' : 'Hide ') + name); t.title = col ? 'Show' : 'Hide';
        const sx = h.parentElement && h.parentElement.classList.contains('sx') ? h.parentElement : null;
        if (sx) { if (sx.hasAttribute('data-collapsed') !== col) sx.toggleAttribute('data-collapsed', col); }
        else (owned(h) || []).forEach((n) => { if (n.hasAttribute('data-cl-hid') !== col) n.toggleAttribute('data-cl-hid', col); });
      });
    } finally { busy = false; }
  }
  function toggle(h) {
    const k = keyOf(h); if (ST[k]) delete ST[k]; else ST[k] = 1; saveSt(); decorate();
    const t = h.querySelector(':scope > .cl-t'); if (t && document.activeElement !== t && h.contains(document.activeElement)) t.focus({ preventScroll: true });
  }
  document.addEventListener('click', (e) => {
    const h = e.target.closest && e.target.closest('main h2.sec'); if (!h) return;
    if (e.target.closest('.sgrip, a, input, select, textarea') || (e.target.closest('button') && !e.target.closest('.cl-t'))) return;
    toggle(h);
  });
  const mainEl = document.getElementById('main');
  if (mainEl) new MutationObserver(() => { if (!busy) decorate(); }).observe(mainEl, { childList: true, subtree: true });
  window.DITShell = { collapsed: () => ({ ...ST }), toggle: (h) => toggle(h), decorate, sheetOpen };
  decorate();
})();

/* the banner band: --bars-h follows the height of #bars (connection lost + drive question), so #barsgap and the sticky toolbars make room for it (shell.css) */
(() => {
  const bars = document.getElementById('bars'); if (!bars) return;
  let last = -1;
  const sync = () => { const h = bars.offsetHeight || 0; if (h !== last) { last = h; document.documentElement.style.setProperty('--bars-h', h + 'px'); } };
  try { new ResizeObserver(sync).observe(bars); } catch (e) {}
  new MutationObserver(sync).observe(bars, { attributes: true, childList: true, subtree: true, characterData: true });
  window.addEventListener('resize', sync); sync();
})();
