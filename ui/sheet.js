/* 2T5 shared UI kit: sheet / drawer focus trap (round 2, K-01; ).
   For a drawer or sheet that is NOT a native <dialog> (an <aside> toggled by a class). Native <dialog>.showModal() already traps focus: use KitDialog for those.

   const t = KitSheet.trap(panelEl, { onClose: closeMyDrawer, opener: btnEl, initialFocus: '#q' });   // call when it opens
   t.release();                                                                                         // call when it closes (any way)

   While trapped: the panel is role="dialog" aria-modal="true"; every other child of <body> is `inert` (and aria-hidden), Tab and Shift+Tab cycle inside
   the panel (also in a browser that ignores inert), Esc calls onClose, focus moves in, and release() puts everything back and returns focus to the opener
   (default: the element that was focused when trap() ran). Safe to call twice; the kit toast region and the panel's own scrim are never made inert. */
(function () {
  'use strict';
  var FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),textarea:not([disabled]),summary,[tabindex]:not([tabindex="-1"])';
  var active = [];

  function visible(el) { return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length); }
  function focusables(panel) { return Array.prototype.filter.call(panel.querySelectorAll(FOCUSABLE), visible); }

  function trap(panel, opts) {
    opts = opts || {};
    var returnTo = opts.opener || document.activeElement;
    var prior = { role: panel.getAttribute('role'), modal: panel.getAttribute('aria-modal'), tab: panel.getAttribute('tabindex') };
    var changed = [];
    panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'true');
    if (!panel.hasAttribute('aria-label') && !panel.hasAttribute('aria-labelledby')) panel.setAttribute('aria-label', opts.label || 'Panel');
    if (panel.tabIndex < 0 && prior.tab === null) panel.setAttribute('tabindex', '-1');

    // the panel may be nested: walk up so each ancestor's OTHER children are made inert (never the panel's own scrim: pass opts.keep(el) for it)
    var exempt = function (el) {
      return el.classList.contains('kit-toasts') || el.classList.contains('kit-theme-menu') || el.classList.contains('kit-theme-scrim') || el.tagName === 'SCRIPT' || el.tagName === 'STYLE' || el.tagName === 'LINK' || (opts.keep && opts.keep(el));
    };
    var node = panel;
    while (node && node !== document.body && node.parentNode) {
      var par = node.parentNode, self = node;
      Array.prototype.forEach.call(par.children, function (sib) {
        if (sib === self || exempt(sib)) return;
        changed.push({ el: sib, inert: sib.inert, aria: sib.getAttribute('aria-hidden') });
        sib.inert = true; sib.setAttribute('aria-hidden', 'true');
      });
      node = par;
    }

    function onKey(e) {
      if (e.key === 'Escape') {
        if (active[active.length - 1] !== handle) return;
        e.preventDefault(); e.stopPropagation(); if (typeof opts.onClose === 'function') opts.onClose('escape'); return;
      }
      if (e.key !== 'Tab' || active[active.length - 1] !== handle) return;
      var f = focusables(panel);
      if (!f.length) { e.preventDefault(); panel.focus(); return; }
      var first = f[0], last = f[f.length - 1], cur = document.activeElement;
      if (!panel.contains(cur)) { e.preventDefault(); first.focus(); }
      else if (e.shiftKey && (cur === first || cur === panel)) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && cur === last) { e.preventDefault(); first.focus(); }
    }
    function onFocusIn(e) { if (active[active.length - 1] === handle && !panel.contains(e.target) && !(e.target.closest && e.target.closest('.kit-toasts, .kit-theme-menu'))) { var f = focusables(panel); (f[0] || panel).focus(); } }
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('focusin', onFocusIn, true);

    var handle = {
      panel: panel,
      release: function () {
        if (!handle.live) return; handle.live = false;
        document.removeEventListener('keydown', onKey, true);
        document.removeEventListener('focusin', onFocusIn, true);
        active = active.filter(function (h) { return h !== handle; });
        changed.forEach(function (c) {
          c.el.inert = c.inert;
          if (c.aria === null) c.el.removeAttribute('aria-hidden'); else c.el.setAttribute('aria-hidden', c.aria);
        });
        if (prior.role === null) panel.removeAttribute('role'); else panel.setAttribute('role', prior.role);
        if (prior.modal === null) panel.removeAttribute('aria-modal'); else panel.setAttribute('aria-modal', prior.modal);
        if (prior.tab === null) panel.removeAttribute('tabindex');
        if (returnTo && returnTo.isConnected && typeof returnTo.focus === 'function') returnTo.focus({ preventScroll: true });
      },
      live: true
    };
    active.push(handle);
    var start = opts.initialFocus ? (typeof opts.initialFocus === 'string' ? panel.querySelector(opts.initialFocus) : opts.initialFocus) : null;
    (start || focusables(panel)[0] || panel).focus({ preventScroll: true });
    return handle;
  }

  /* K-B2: a full drawer / bottom sheet behaviour in one call.
       const d = KitSheet.drawer(panelEl, { openClass: 'on', scrim: scrimEl, handle: '.grab', onClose: fn });
       d.open(openerEl);  d.close();  d.isOpen()
     Closed = `inert` + aria-hidden (its controls cannot be focused or tapped), the open class and the scrim are off. Open = trap(), the class and scrim on,
     focus in; close returns focus to the opener. Swipe down on the handle (or the panel's top 48 px) past 70 px closes it. aria-modal while open. */
  function drawer(panel, o) {
    o = o || {};
    var cls = o.openClass || 'open', scrim = typeof o.scrim === 'string' ? document.querySelector(o.scrim) : o.scrim, t = null, isOpen = false;
    panel.inert = true; panel.setAttribute('aria-hidden', 'true');
    function open(opener) {
      if (isOpen) return; isOpen = true;
      panel.inert = false; panel.removeAttribute('aria-hidden'); panel.classList.add(cls); if (scrim) { scrim.classList.add(cls); scrim.hidden = false; }
      t = trap(panel, { opener: opener, onClose: function () { close(); }, initialFocus: o.initialFocus, label: o.label, keep: function (el) { return el === scrim || (o.keep && o.keep(el)); } });
      if (typeof o.onOpen === 'function') o.onOpen();
    }
    function close() {
      if (!isOpen) return; isOpen = false;
      panel.classList.remove(cls); if (scrim) { scrim.classList.remove(cls); if (o.hideScrim) scrim.hidden = true; }
      panel.style.transform = ''; panel.style.transition = ''; if (typeof resetMv === 'function') resetMv();
      if (t) { t.release(); t = null; }
      panel.inert = true; panel.setAttribute('aria-hidden', 'true');
      if (typeof o.onClose === 'function') o.onClose();
    }
    if (scrim) scrim.addEventListener('click', close);
    // o.moveEl: the element that slides (default the panel itself); use it when the panel is a full-screen wrapper around a smaller sheet
    var mv = o.moveEl ? (typeof o.moveEl === 'string' ? panel.querySelector(o.moveEl) : o.moveEl) : panel;
    var handle = typeof o.handle === 'string' ? panel.querySelector(o.handle) : o.handle, y0 = null, dy = 0;
    mv.addEventListener('touchstart', function (e) {
      var r = mv.getBoundingClientRect(), y = e.touches[0].clientY;
      y0 = ((handle && handle.contains(e.target)) || y - r.top < 48) ? y : null; dy = 0;
    }, { passive: true });
    mv.addEventListener('touchmove', function (e) {
      if (y0 === null) return; dy = Math.max(0, e.touches[0].clientY - y0);
      if (dy > 0) { mv.style.transition = 'none'; mv.style.transform = 'translateY(' + dy + 'px)'; }
    }, { passive: true });
    mv.addEventListener('touchend', function () {
      if (y0 === null) return; var d = dy; y0 = null; dy = 0;
      if (d > 70) { close(); return; }
      mv.style.transition = ''; mv.style.transform = '';
    }, { passive: true });
    var resetMv = function () { mv.style.transform = ''; mv.style.transition = ''; };
    return { open: open, close: close, isOpen: function () { return isOpen; } };
  }

  /* swipe-down-to-close for a sheet you manage yourself: KitSheet.swipeDown(sheetEl, closeFn, {handle: '.grab'}) (touch only; past 70 px closes, else it snaps back) */
  function swipeDown(el, onClose, o) {
    o = o || {}; var handle = typeof o.handle === 'string' ? el.querySelector(o.handle) : o.handle, y0 = null, dy = 0;
    el.addEventListener('touchstart', function (e) { var r = el.getBoundingClientRect(), y = e.touches[0].clientY; y0 = ((handle && handle.contains(e.target)) || y - r.top < 48) ? y : null; dy = 0; }, { passive: true });
    el.addEventListener('touchmove', function (e) { if (y0 === null) return; dy = Math.max(0, e.touches[0].clientY - y0); if (dy > 0) { el.style.transition = 'none'; el.style.transform = 'translateY(' + dy + 'px)'; } }, { passive: true });
    el.addEventListener('touchend', function () {
      if (y0 === null) return; var d = dy; y0 = null; dy = 0; el.style.transition = ''; el.style.transform = '';
      if (d > 70) onClose();
    }, { passive: true });
  }

  window.KitSheet = { trap: trap, drawer: drawer, swipeDown: swipeDown };
})();
