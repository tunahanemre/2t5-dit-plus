'use strict';
/* feature/calc-layout: small shared helpers for names that must stay on ONE line (loaded after app.js; uses esc from app.js).
   nmHtml(name): the name on one line; when it does not fit it is cut in the MIDDLE (start ... end kept), the full name in the tooltip. */
function nmHtml(name, tail) {
  const s = String(name == null ? '' : name), t = tail || 9;
  if (s.length <= t + 6) return `<span class="nm" title="${esc(s)}"><span class="nm-a">${esc(s)}</span></span>`;
  return `<span class="nm" title="${esc(s)}"><span class="nm-a">${esc(s.slice(0, -t))}</span><span class="nm-b">${esc(s.slice(-t))}</span></span>`;
}
/* Drives that must never be offered as a camera card: the server decides (never_card in the drive list, from DIT_NEVER_CARD_NAME_RE and the system lists; chain.mark_card refuses them too). This fallback only reads the reason text. */
function neverCard(c) { return /backup drive|archive/i.test(String(c && c.why || '')); }
