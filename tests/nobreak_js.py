"""Shared by tests/ui_report_nobreak.py and tests/ui_tables_nobreak.py: the browser-side check "no cell breaks inside a word".
A TOKEN is a run of characters between whitespace and the separators - / _ . : , ; ( ) and the middle dot: a long path may wrap at its separators (that is allowed), but a token must stay on one line.
For every text node under `root` selectors, each token gets a Range; if its client rects sit on more than one line, the word is broken. Also: a cell whose content overflows it (cut) is reported."""
BROKEN = r"""(roots) => {
  const bad = [], seen = new Set(); let tokens = 0, cells = 0;
  const TOK = /[^\s\-\/_.:,;()·›→]+/g;
  for (const rs of roots) for (const root of document.querySelectorAll(rs)) {
    if (!root.getClientRects().length) continue;
    const cs0 = getComputedStyle(root); if (cs0.visibility === 'hidden') continue;
    cells++;
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n;
    while ((n = w.nextNode())) {
      const p = n.parentElement; if (!p || ['SCRIPT', 'STYLE'].includes(p.tagName)) continue;
      const cs = getComputedStyle(p); if (cs.display === 'none' || cs.visibility === 'hidden' || !p.getClientRects().length) continue;
      const t = n.nodeValue; let m; TOK.lastIndex = 0;
      while ((m = TOK.exec(t))) {
        if (m[0].length < 2) continue;
        const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + m[0].length);
        const tops = new Set(Array.from(r.getClientRects()).filter((x) => x.width > 0).map((x) => Math.round(x.top / 2)));
        tokens++;
        if (tops.size > 1) { const key = m[0] + '|' + (root.className || root.tagName); if (!seen.has(key)) { seen.add(key); bad.push([m[0].slice(0, 30), (root.closest('table') ? 'table' : root.tagName) + '.' + (root.className || ''), (p.closest('h2,th,td,dt,dd') || p).tagName]); } }
      }
    }
  }
  return { bad, tokens, cells };
}"""

CUTCELLS = r"""(roots) => {
  const bad = [];
  for (const rs of roots) for (const e of document.querySelectorAll(rs)) {
    if (!e.getClientRects().length) continue;
    if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== 'visible') bad.push([(e.textContent || '').trim().slice(0, 30), e.scrollWidth, e.clientWidth]);
  }
  return bad;
}"""


# no table cell and no list row is top / baseline aligned (part 2).
TOPCELLS = r"""() => {
  const bad = [];
  document.querySelectorAll('td, th').forEach((e) => {
    if (!e.getClientRects().length) return; const cs = getComputedStyle(e);
    if (cs.display !== 'table-cell') return;                    /* the phone card tables (table.rt) are blocks: their rows are flex, checked below */
    if (['top', 'baseline', 'text-top', 'super'].includes(cs.verticalAlign) && e.getBoundingClientRect().height > 0) bad.push(['cell', e.tagName + '.' + String(e.className).slice(0, 20), cs.verticalAlign, (e.textContent || '').trim().slice(0, 20)]);
  });
  document.querySelectorAll('.clr, .sn-row, .sf-w, .sf-gap, .fm-list li, .loc-doc li').forEach((e) => {
    if (!e.getClientRects().length) return; const cs = getComputedStyle(e);
    if (['flex-start', 'start', 'baseline', 'first baseline'].includes(cs.alignItems)) bad.push(['row', e.tagName + '.' + String(e.className).slice(0, 20), cs.alignItems, (e.textContent || '').trim().slice(0, 20)]);
  });
  return bad;
}"""
