'use strict';
/* feature/calc-layout: small shared helpers for names that must stay on ONE line (loaded after app.js; uses esc from app.js).
   nmHtml(name): the name on one line; when it does not fit it is cut in the MIDDLE (start ... end kept), the full name in the tooltip. */
function nmHtml(name, tail) {
  const s = String(name == null ? '' : name), t = tail || 9;
  if (s.length <= t + 6) return `<span class="nm" title="${esc(s)}"><span class="nm-a">${esc(s)}</span></span>`;
  return `<span class="nm" title="${esc(s)}"><span class="nm-a">${esc(s.slice(0, -t))}</span><span class="nm-b">${esc(s.slice(-t))}</span></span>`;
}
/* Drives that must never be offered as a camera card (mirrors dit/config.py NEVER_CARD_NAME_RE; the server refuses them too: chain.mark_card). */
const NEVER_CARD_RE = /^(STUDIO-.*|4TEX?\d+.*)$/i;
function neverCard(c) { return NEVER_CARD_RE.test(String(c && c.name || '')) || /backup drive|archive/i.test(String(c && c.why || '')); }
