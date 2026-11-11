'use strict';
/* Starts the page once every script has registered its view (the Live, Library, Calculator, Group and Agents views live in their own files). */
(async () => {
  try {
    if (location.hash === '#calc') S.view = 'calc';
    else if ((location.hash || '').indexOf('#library') === 0) S.view = 'library';
  } catch (e) {}
  initDrag();
  await poll();
  /* no deep link and nothing in this browser's own memory: open on the page this user last had on this Mac (layout store 'view') */
  try { if (!location.hash && !localStorage.getItem('dit-view') && typeof lastView === 'function') S.view = lastView(); } catch (e) {}
  /* first run, or a required item is missing: "Get this Mac ready" opens by itself (once per browser session); it is never left as the remembered page */
  if (window.DITReady) { try { await DITReady.load(); } catch (e) {} if (DITReady.shouldOpen()) S.view = 'ready'; else if (S.view === 'ready') S.view = 'offload'; }
  await show(S.view);
  loop();
})();
