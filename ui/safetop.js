/* keep the top bar below the iOS status bar / Dynamic Island.
   --safe-top is env(safe-area-inset-top) (app.css). In a Home Screen web app iOS can report 0 while the page is still drawn under the status bar;
   then, and only then, a minimum is applied. All three must hold: standalone, the inset reads 0, and the page fills the whole screen (nothing drawn by the system above it).
   No device-model or UA sniffing. */
(function () {
  var FALLBACK = 59;                       /* Dynamic Island height; older notch phones (47) just get a few px of air */
  var root = document.documentElement;
  var probe = document.createElement('div');
  probe.style.cssText = 'position:fixed;left:0;top:0;width:0;visibility:hidden;pointer-events:none;padding-top:env(safe-area-inset-top,0px)';
  function apply() {
    try {
      if (!probe.parentNode) (document.body || root).appendChild(probe);
      var env = parseFloat(getComputedStyle(probe).paddingTop) || 0;
      var standalone = navigator.standalone === true || (window.matchMedia && matchMedia('(display-mode: standalone)').matches);
      var underBar = window.innerHeight >= screen.height - 1;      /* the page spans the full screen height: it is under the status bar */
      var narrow = Math.min(screen.width, screen.height) <= 500;   /* phone-sized screen */
      if (standalone && env === 0 && underBar && narrow) { root.style.setProperty('--safe-top', FALLBACK + 'px'); root.setAttribute('data-safe-fb', '1'); }
      else if (root.hasAttribute('data-safe-fb')) { root.style.removeProperty('--safe-top'); root.removeAttribute('data-safe-fb'); }
    } catch (e) {}
  }
  window.__safeTopApply = apply;
  apply(); document.addEventListener('DOMContentLoaded', apply);
  addEventListener('resize', apply); addEventListener('orientationchange', apply); addEventListener('pageshow', apply);
  document.addEventListener('visibilitychange', apply);
})();
