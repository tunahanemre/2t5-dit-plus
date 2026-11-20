/* 2T5 shared UI kit: links that open a new tab get ONE convention (round 2, K-B8).
   KitExt.apply(root?) sets rel="noopener noreferrer" and aria-label="Open <visible name> in a new tab" on every a[target=_blank]
   that does not already say so; the visible arrow icon stays as it is. Runs once at DOMContentLoaded; call KitExt.apply(container) after you render new links. */
(function () {
  'use strict';
  function apply(root) {
    Array.prototype.forEach.call((root || document).querySelectorAll('a[target="_blank"]'), function (a) {
      var rel = (a.getAttribute('rel') || '').split(/\s+/).filter(Boolean);
      ['noopener', 'noreferrer'].forEach(function (r) { if (rel.indexOf(r) < 0) rel.push(r); });
      a.setAttribute('rel', rel.join(' '));
      var label = a.getAttribute('aria-label') || '';
      if (/new tab|new window/i.test(label) || /new tab|new window/i.test(a.textContent || '')) return;
      var name = (a.getAttribute('aria-label') || a.textContent || a.getAttribute('title') || a.getAttribute('href') || 'link').replace(/[↗→↪⧉]/g, '').replace(/\s+/g, ' ').trim().replace(/^open\s+/i, '');
      a.setAttribute('aria-label', 'Open ' + name + ' in a new tab');
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { apply(); }); else apply();
  window.KitExt = { apply: apply };
})();
