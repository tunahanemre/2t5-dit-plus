/* 2T5 shared UI kit: input modality tracker.
   Idea adapted from meta/astryx (MIT), Copyright (c) 2026 Meta Platforms, Inc. See LICENSE-THIRD-PARTY.md.
   Sets <html data-modality="keyboard|pointer">. focus.css hides the ring on buttons/links for "pointer".
   Starts as "keyboard" so a programmatic focus before any input still shows the ring. No dependencies. */
(function () {
  'use strict';
  var root = document.documentElement;
  var current = null;
  var IGNORE = { Shift: 1, Control: 1, Alt: 1, Meta: 1, CapsLock: 1, Escape: 0 };

  function set(m) {
    if (m === current) return;
    current = m;
    root.setAttribute('data-modality', m);
  }
  set('keyboard');

  document.addEventListener('keydown', function (e) {
    if (e.metaKey || e.ctrlKey || e.altKey) return;          // shortcuts are not navigation
    if (IGNORE[e.key]) return;
    set('keyboard');
  }, true);
  ['pointerdown', 'mousedown', 'touchstart'].forEach(function (t) {
    document.addEventListener(t, function () { set('pointer'); }, true);
  });

  window.KitModality = { get: function () { return current; } };
})();
