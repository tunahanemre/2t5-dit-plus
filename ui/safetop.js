/* 2T5 shared UI kit: keep the header below the iOS status bar / Dynamic Island (borrowed from Drive+/Shots+ safetop.js).
   tokens.css defines --safe-top: env(safe-area-inset-top). In a Home Screen web app iOS can report 0 while the page is still drawn under the status bar; then,
   and only then, a minimum of 59 px is set inline on <html> (it beats the :root default) and data-safe-fb="1" is set. All three must hold: standalone,
   the inset reads 0, and the page fills the whole screen. No device-model or UA sniffing. Load it in <head>, after tokens.css. */
(function () {
  var FALLBACK = 59, root = document.documentElement, probe = document.createElement('div');
  probe.style.cssText = 'position:fixed;left:0;top:0;width:0;visibility:hidden;pointer-events:none;padding-top:env(safe-area-inset-top,0px)';
  function apply() {
    try {
      if (!probe.parentNode) (document.body || root).appendChild(probe);
      var env = parseFloat(getComputedStyle(probe).paddingTop) || 0;
      var standalone = navigator.standalone === true || (window.matchMedia && matchMedia('(display-mode: standalone)').matches);
      var underBar = window.innerHeight >= screen.height - 1;
      var narrow = Math.min(screen.width, screen.height) <= 500;
      if (standalone && env === 0 && underBar && narrow) { root.style.setProperty('--safe-top', FALLBACK + 'px'); root.setAttribute('data-safe-fb', '1'); }
      else if (root.hasAttribute('data-safe-fb')) { root.style.removeProperty('--safe-top'); root.removeAttribute('data-safe-fb'); }
    } catch (e) {}
  }
  window.__safeTopApply = apply;
  apply(); document.addEventListener('DOMContentLoaded', apply);
  addEventListener('resize', apply); addEventListener('orientationchange', apply); addEventListener('pageshow', apply);
  document.addEventListener('visibilitychange', apply);
})();
