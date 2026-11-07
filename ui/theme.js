'use strict';
/* Theme: Dark / Light ("Sun") / System, remembered per user in this browser (localStorage 'dit-theme'). Loaded in <head> so data-theme is set before the first paint.
   System follows the OS and changes with it. The header button (#theme) opens a three-item menu; Esc closes it and focus returns to the button; arrow keys move.
   Older builds stored just 'dark' or 'light': both still read fine. A stored value that is none of the three falls back to Dark, the Monitor default. */
(() => {
  const K = 'dit-theme', root = document.documentElement, mq = matchMedia('(prefers-color-scheme:dark)');
  const ITEMS = [['dark', 'Dark'], ['light', 'Light'], ['system', 'System']];
  const get = () => { try { const v = localStorage.getItem(K); if (v === 'dark' || v === 'light' || v === 'system') return v; } catch (e) {} return 'dark'; };
  function apply(p) {
    const eff = p === 'system' ? (mq.matches ? 'dark' : 'light') : p;
    root.dataset.theme = eff; root.dataset.pref = p;
    let m = document.querySelector('meta[name=theme-color]');
    if (!m) { m = document.createElement('meta'); m.name = 'theme-color'; document.head.appendChild(m); }
    m.content = eff === 'dark' ? '#06070A' : '#E7EAEF';
    const b = document.getElementById('theme');
    if (b) { b.dataset.pref = p; b.setAttribute('aria-label', 'Theme: ' + ITEMS.find((x) => x[0] === p)[1] + '. Change'); b.title = 'Theme: ' + ITEMS.find((x) => x[0] === p)[1]; }
  }
  function set(p) { try { localStorage.setItem(K, p); } catch (e) {} apply(p); }
  apply(get());
  document.addEventListener('DOMContentLoaded', () => apply(get()));
  mq.addEventListener('change', () => { if (get() === 'system') apply('system'); });
  window.DITTheme = { get, set };

  const IC = {
    dark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
    light: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    system: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12"/><path d="M8 20h8M12 16v4"/></svg>',
  };
  const CK = '<svg class="ck" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  let menu = null;
  function close(focus) {
    if (!menu) return; menu.remove(); menu = null;
    const b = document.getElementById('theme'); if (b) { b.setAttribute('aria-expanded', 'false'); if (focus) b.focus(); }
  }
  function open() {
    const b = document.getElementById('theme'); if (!b) return;
    const cur = get();
    menu = document.createElement('div'); menu.className = 'menu'; menu.id = 'thememenu'; menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'Theme');
    menu.innerHTML = ITEMS.map(([v, l]) => `<button type="button" role="menuitemradio" data-theme-set="${v}" aria-checked="${v === cur}" tabindex="${v === cur ? 0 : -1}">${IC[v]}<span>${l}</span>${v === cur ? CK : ''}</button>`).join('');
    document.body.appendChild(menu);
    const r = b.getBoundingClientRect(); menu.style.position = 'fixed'; menu.style.top = (r.bottom + 4) + 'px'; menu.style.left = Math.max(8, Math.min(innerWidth - menu.offsetWidth - 8, r.right - menu.offsetWidth)) + 'px';
    b.setAttribute('aria-expanded', 'true');
    (menu.querySelector('[aria-checked=true]') || menu.firstElementChild).focus();
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('#theme');
    if (b) { menu ? close(true) : open(); return; }
    const it = e.target.closest && e.target.closest('[data-theme-set]');
    if (it) { set(it.dataset.themeSet); const txt = ITEMS.find((x) => x[0] === it.dataset.themeSet)[1]; close(true); try { if (typeof toast === 'function') toast('Theme: ' + txt, 1500); } catch (x) {} return; }
    if (menu && !e.target.closest('.menu')) close(false);
  });
  document.addEventListener('keydown', (e) => {
    if (!menu) return;
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); return; }
    if (e.key === 'Tab') { close(false); return; }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
    e.preventDefault(); const bs = [...menu.querySelectorAll('button')], i = bs.indexOf(document.activeElement);
    const n = e.key === 'Home' ? 0 : e.key === 'End' ? bs.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : bs.length - 1)) % bs.length; bs[n].focus();
  }, true);
})();
