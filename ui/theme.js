'use strict';
/* 2T5 shared theme switch. Dark / Light / Blue / System, remembered per viewer in this browser, set before first paint.
   Borrowed from dit-server/code/ui/theme.js (DIT+), made app-neutral: per-app storage key, per-app default, one-time migration hook.

   Load it in <head>, synchronously, AFTER tokens.css and theme.css (so data-theme is on <html> before the first paint = no flash):
     <script src="theme.js" data-key="myapp-theme"></script>
   and put one button where the old toggle was:   <button type="button" id="theme" aria-haspopup="menu" aria-expanded="false"></button>
   (any element with id="theme" or data-kit-theme; theme.js fills in the icon and the aria-label, opens the menu, Esc closes, arrows move).

   Script attributes (all optional):
     data-key="myapp-theme"      localStorage key (default "kit-theme"). Use ONE per app so apps do not share a choice.
     data-default="dark"         what a viewer with no stored choice gets (default dark: "Always Dark", 2026-11-19). Leave it off; only Cars+ (light only) differs.
     data-migrate="light:blue"   ONCE per browser, a stored "light" becomes "blue" (DIT+ only: its old light WAS the blue set). Flag key: <key>-m1.
     data-from="old-key,other"   legacy keys read once when <key> is empty (value must be dark|light|blue|system).
   System follows the device and changes with it: dark -> Dark, light -> Light (never Blue).
   For checks only: window.__KIT_FORCE_THEME = 'dark|light|blue' set by an init script beats everything and is never stored.
   Sets on <html>: data-theme = the effective set (dark|light|blue), data-pref = what the viewer chose (incl. system). Updates every
   <meta name="theme-color"> (dark #06070A, light #F5F1EC, blue #E7EAEF). Fires 'kit-theme-change' on document, detail {pref, theme}.
   Extra menu items below the four themes (Hub+ "Reset panel layout"): window.KitThemeExtra = [{label, icon, run}] set before the menu opens.
   Static pages with no JS: tokens.css alone follows the device; put data-theme on <html> to force a set. */
(() => {
  const S = document.currentScript, ds = (S && S.dataset) || {};
  const K = ds.key || 'kit-theme', root = document.documentElement, mq = matchMedia('(prefers-color-scheme:dark)');
  const OK = ['dark', 'light', 'blue', 'system'];
  const DEF = OK.includes(ds.default) ? ds.default : 'dark';   /* Always Dark (2026-11-19): the device is read ONLY when the viewer chose System */
  const ITEMS = [['dark', 'Dark'], ['light', 'Light'], ['blue', 'Blue'], ['system', 'System']];
  const LABEL = Object.fromEntries(ITEMS);
  const COLOR = { dark: '#06070A', light: '#F5F1EC', blue: '#E7EAEF' };
  const rd = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
  const wr = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  function migrate() {
    const m = (ds.migrate || '').split(':'), MK = K + '-m1';
    if (m.length === 2 && !rd(MK)) { if (rd(K) === m[0]) wr(K, m[1]); wr(MK, '1'); }
  }
  function get() {
    if (OK.slice(0, 3).includes(window.__KIT_FORCE_THEME)) return window.__KIT_FORCE_THEME;
    let v = rd(K);
    if (!OK.includes(v) && ds.from) for (const k of ds.from.split(',')) { const o = rd(k.trim()); if (OK.includes(o)) { v = o; break; } }
    return OK.includes(v) ? v : DEF;
  }
  const eff = (p) => (p === 'system' ? (mq.matches ? 'dark' : 'light') : p);
  const IC = {
    dark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
    light: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    blue: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3c3.4 4.1 6 7.2 6 10.5a6 6 0 0 1-12 0C6 10.2 8.6 7.1 12 3z"/></svg>',
    system: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12"/><path d="M8 20h8M12 16v4"/></svg>',
  };
  const CK = '<svg class="ck" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
  const btns = () => document.querySelectorAll('#theme, [data-kit-theme]');
  function apply(p, silent) {
    const t = eff(p), changed = root.dataset.theme !== t || root.dataset.pref !== p;
    root.dataset.theme = t; root.dataset.pref = p;
    const metas = document.querySelectorAll('meta[name=theme-color]');
    if (!metas.length && document.head) { const m = document.createElement('meta'); m.name = 'theme-color'; document.head.appendChild(m); }
    document.querySelectorAll('meta[name=theme-color]').forEach((m) => { m.removeAttribute('media'); m.content = COLOR[t]; });
    btns().forEach((b) => {
      b.dataset.pref = p; b.setAttribute('aria-label', 'Theme: ' + LABEL[p] + '. Change'); b.title = 'Theme: ' + LABEL[p];
      if (b.getAttribute('aria-haspopup') !== 'menu') b.setAttribute('aria-haspopup', 'menu');
      if (!b.hasAttribute('aria-expanded')) b.setAttribute('aria-expanded', 'false');
      let ic = b.querySelector('.kit-theme-ic');
      if (!ic) { b.textContent = ''; ic = document.createElement('span'); ic.className = 'kit-theme-ic'; ic.setAttribute('aria-hidden', 'true'); b.appendChild(ic); }
      ic.innerHTML = IC[p];
    });
    if (changed && !silent) document.dispatchEvent(new CustomEvent('kit-theme-change', { detail: { pref: p, theme: t } }));
  }
  function set(p) { if (!OK.includes(p)) return; wr(K, p); apply(p); }
  migrate();
  apply(get(), true);
  document.addEventListener('DOMContentLoaded', () => apply(get(), true));
  mq.addEventListener('change', () => { if (get() === 'system') apply('system'); });
  window.addEventListener('storage', (e) => { if (e.key === K) apply(get()); });
  window.KitTheme = { get, set, key: K, options: OK.slice() };

  let menu = null;
  function close(focus) {
    if (!menu) return; menu.remove(); menu = null;
    btns().forEach((b) => { b.setAttribute('aria-expanded', 'false'); });
    if (focus && menu !== undefined) { const b = lastBtn; if (b && b.isConnected) b.focus(); }
  }
  let lastBtn = null;
  function open(b) {
    lastBtn = b; const cur = get();
    menu = document.createElement('div'); menu.className = 'kit-theme-menu'; menu.id = 'thememenu'; menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'Theme');
    const ex = Array.isArray(window.KitThemeExtra) ? window.KitThemeExtra : [];   // app extras under the four themes: [{label, icon (svg string), run()}]
    menu.innerHTML = ITEMS.map(([v, l]) => `<button type="button" role="menuitemradio" data-theme-set="${v}" aria-checked="${v === cur}" tabindex="${v === cur ? 0 : -1}">${IC[v]}<span>${l}</span>${v === cur ? CK : ''}</button>`).join('')
      + (ex.length ? '<hr class="kit-theme-sep">' + ex.map((x, i) => `<button type="button" role="menuitem" data-kit-extra="${i}" tabindex="-1">${x.icon || ''}<span>${x.label}</span></button>`).join('') : '');
    document.body.appendChild(menu);
    const r = b.getBoundingClientRect(); menu.style.position = 'fixed';
    const below = r.bottom + 4, h = menu.offsetHeight;
    menu.style.top = (below + h > innerHeight - 8 ? Math.max(8, r.top - h - 4) : below) + 'px';
    menu.style.left = Math.max(8, Math.min(innerWidth - menu.offsetWidth - 8, r.right - menu.offsetWidth)) + 'px';
    b.setAttribute('aria-expanded', 'true');
    (menu.querySelector('[aria-checked=true]') || menu.firstElementChild).focus();
  }
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('#theme, [data-kit-theme]');
    if (b) { menu ? close(true) : open(b); return; }
    const it = e.target.closest && e.target.closest('[data-theme-set]');
    if (it) { set(it.dataset.themeSet); close(true); return; }
    const xe = e.target.closest && e.target.closest('[data-kit-extra]');
    if (xe) { const x = (window.KitThemeExtra || [])[+xe.dataset.kitExtra]; close(true); if (x && typeof x.run === 'function') x.run(); return; }
    if (menu && !e.target.closest('.kit-theme-menu')) close(false);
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
