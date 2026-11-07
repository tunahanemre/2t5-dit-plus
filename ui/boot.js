'use strict';
/* Starts the page once every script has registered its view (the Live, Library, Calculator, Group and Agents views live in their own files). */
(async () => {
  try { if (location.hash === '#calc') S.view = 'calc'; } catch (e) {}
  initDrag();
  await poll();
  await show(S.view);
  loop();
})();
