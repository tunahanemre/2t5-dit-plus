/* 2T5 shared UI kit: boot snippet (round 2, K-02). Registers the kit service worker after load, and nothing else.
   <script src="/boot.js" data-sw="/sw.js"></script>   (data-sw = where the app serves kit sw.js; it must be at the app's ROOT so it controls the whole app)
   No service worker support, or a failed registration, changes nothing: the app works exactly as before. */
(function () {
  'use strict';
  if (!('serviceWorker' in navigator)) return;
  var s = document.currentScript, path = (s && s.dataset && s.dataset.sw) || '/sw.js';
  window.addEventListener('load', function () { try { navigator.serviceWorker.register(path, { scope: '/' }).catch(function () {}); } catch (e) {} });
})();
