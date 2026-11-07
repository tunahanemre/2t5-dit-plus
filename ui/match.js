'use strict';
/* Match view (Clips > Match): video on the left, sound on the right, a curved connector per link in the pair colour (solid = matched, thick = set by hand, dashed = check drift),
   labelled with method, offset and confidence. One WAV that spans two clips shows two connectors out of one card; an A and a B camera sharing one WAV show two into one card.
   Underneath, a dashed tray: video without sound (each with its best candidates as chips) and sound that belongs to no clip (wild tracks are marked as not meant to pair).
   Pair with the pointer (drag a card onto a card of the other side), with the keyboard (Enter picks a card up, arrows move to the other side, Enter pairs, Esc cancels), or by
   clicking a candidate. A hand pairing is locked and says so. Everything comes from the library payload that the Clips page already loads (c.link.links / cands), refreshed every
   5 s while this view is open. Pairs through POST /api/sync/pair. Uses $, $$, esc, api, toast, KIT, S, DITSync. */
(() => {
  const key = (c) => c.job_id + '|' + c.rel;
  const D = () => window.DITSync;
  const links = (c) => (c.link && c.link.links) || [];
  const base = (n) => String(n || '').split('/').pop();
  let host = null, ctx = null, held = null, drag = null, timer = 0, ro = null, say = null;

  function counts(vids) {
    const by = {}; let pend = 0;
    vids.forEach((v) => { if (v.link && v.link.state === 'pending') pend++; links(v).forEach((l) => { const m = l.locked ? 'by hand' : /camera-wav/.test(l.method || '') ? 'camera WAV' : /^timecode\+/.test(l.method || '') ? 'timecode' : l.method; by[m] = (by[m] || 0) + 1; }); });
    return { by, pend };
  }
  function card(c, side) {
    const lk = links(c), l0 = lk[0], p = l0 && D() ? D().pc(l0.group) : '', sw = p ? `<i class="sw ${p}"></i>` : '', cam = camLetter(c.camera);
    const st = D().state(c), cls = st ? 'st-' + st.id : '';
    const wild = side === 's' && c.sound && c.sound.flags && c.sound.flags.wild;
    const meta = side === 'v' ? [c.camera, c.res].filter(Boolean).join(' · ') : [c.sound && c.sound.recorder && ((c.sound.recorder.make || '') + ' ' + (c.sound.recorder.model || '')).trim(), c.sound && c.sound.rate && c.sound.rate + ' Hz', c.sound && c.sound.duration && D().clock(c.sound.duration)].filter(Boolean).join(' · ');
    const pic = side === 'v' ? (c.thumb ? `<img alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : '<span class="th"></span>')
      : (c.thumb ? `<img class="wv" alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}">` : '');
    const body = `<div class="mt"><b>${esc(c.name || base(c.rel))}</b><span class="small muted">${side === 'v' && cam ? `<i class="sw cam-${cam}"></i>` : ''}${esc(meta)}</span>${wild ? '<span class="chip warn">wild track, not meant to pair</span>' : D().pill(c)}</div>`;
    return `<div class="${side === 'v' ? 'mv' : 'ms-c'} ${p} ${cls}" tabindex="0" role="button" data-mk="${esc(key(c))}" data-side="${side}" aria-label="${side === 'v' ? 'Video' : 'Sound'} ${esc(c.name || base(c.rel))}. Enter picks it up to pair.">${pic}${body}</div>`;
  }
  const pct = (x) => Math.round((+x || 0) * 100);
  const cb = (a, b, o) => `<button type="button" class="cbtn ${pct(o.score) >= 90 ? 'hi' : pct(o.score) >= 70 ? 'mid' : 'lo'}" data-cpair data-v="${esc(a)}" data-a="${esc(b)}" ${S.ro ? 'disabled' : ''}><b>${esc(o.name)}</b><span>${esc(o.method || '')}</span><em>${pct(o.score)}%</em></button>`;
  function trayCard(c, side) {
    const lk = c.link || {}, cands = (lk.cands || []).slice().sort((a, b) => (b.score || 0) - (a.score || 0)).slice(0, 3);
    const chips = cands.map((x) => {
      const o = x.other || { name: x.aname, job_id: x.ajob, rel: x.arel };
      const them = o.job_id + '|' + o.rel;
      return side === 'v' ? cb(key(c), them, { name: o.name || base(o.rel), method: x.method, score: x.score }) : cb(them, key(c), { name: o.name || base(o.rel), method: x.method, score: x.score });
    }).join('');
    return card(c, side).replace(/<\/div>$/, '') + (chips ? `<div class="cands" aria-label="Best candidates">${chips}</div>` : '') + '</div>';
  }

  function paint(h, clips, c) {
    host = h; ctx = c;
    const vids = clips.filter((x) => x.kind === 'video'), snds = clips.filter((x) => x.kind === 'sound');
    if (!vids.length && !snds.length) { host.innerHTML = '<div class="panel list-empty">Nothing to match yet. Video and sound files appear here as soon as their cards are offloaded.</div>'; return; }
    const mv = vids.filter((v) => links(v).length), ms = snds.filter((s) => links(s).length), tv = vids.filter((v) => !links(v).length), ts = snds.filter((s) => !links(s).length);
    const cn = counts(vids), by = Object.entries(cn.by).sort((a, b) => b[1] - a[1]).map(([m, n]) => `${esc(m)} ${n}`).join(' · ');
    const keepFocus = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.mk : null;
    host.innerHTML = `<div class="match"><div class="mhead"><span class="live"><i></i>Matching live</span><b>${mv.length} of ${vids.length}</b><span>video clip${vids.length === 1 ? '' : 's'} matched</span>${by ? `<span class="muted">${by}</span>` : ''}${cn.pend ? `<span class="chip">${cn.pend} waiting for the next sweep</span>` : ''}</div>
      <div class="sr" id="mlive" role="status" aria-live="polite"></div>
      ${mv.length || ms.length ? `<div class="mgrid" id="mgrid"><div class="mcol mcv"><h3>Video</h3>${mv.map((v) => card(v, 'v')).join('')}</div><div class="mcol mcs"><h3>Sound</h3>${ms.map((s) => card(s, 's')).join('')}</div><svg class="mlines" id="mlines" aria-hidden="true"></svg></div>`
        : '<div class="panel list-empty">No pairs yet. Matching runs by itself as the evidence arrives; you can also pair a card by hand below.</div>'}
      <div class="tray" id="mtray"><h3>Unmatched</h3><div class="muted small">Pick a candidate to pair, drag a card onto one of the other side, or open it for more. A pairing made by hand is locked.</div>
        ${tv.length || ts.length ? `<div class="trow"><div class="tcol tv">${tv.map((v) => trayCard(v, 'v')).join('') || '<div class="muted small">Every video clip has sound.</div>'}</div><div class="tcol ts">${ts.map((s) => trayCard(s, 's')).join('') || '<div class="muted small">Every sound file is paired.</div>'}</div></div>` : '<div class="muted" style="margin-top:8px">Nothing unmatched. Every clip has its sound and every sound file its clip.</div>'}</div></div>`;
    say = $('#mlive', host);
    lines(); if (!ro && window.ResizeObserver) { ro = new ResizeObserver(() => lines()); }
    if (ro) { ro.disconnect(); const g = $('#mgrid', host); if (g) ro.observe(g); }
    $$('img', host).forEach((im) => { if (!im.complete) im.addEventListener('load', lines, { once: true }); });
    if (keepFocus) { const f = $(`[data-mk="${CSS.escape(keepFocus)}"]`, host); if (f) f.focus({ preventScroll: true }); }
    if (held) { const f = $(`[data-mk="${CSS.escape(held)}"]`, host); if (f) f.classList.add('held'); }
    if (!timer) timer = setInterval(tick, 5000);
  }
  function tick() {
    const live = host && host.isConnected && window.DITSlate && window.DITSlate.L.kind === 'match';
    if (!live) { clearInterval(timer); timer = 0; return; }
    if (document.hidden || drag || held || KIT.layers.length) return;
    if ($('#lq') && document.activeElement === $('#lq')) return;
    ctx.reload().catch(() => {});
  }

  /* ---- connectors ---- */
  function lines() {
    const g = host && $('#mgrid', host), svg = g && $('#mlines', g); if (!g || !svg) return;
    const gr = g.getBoundingClientRect(); svg.setAttribute('width', gr.width); svg.setAttribute('height', gr.height); svg.setAttribute('viewBox', `0 0 ${gr.width} ${gr.height}`); svg.style.height = gr.height + 'px';
    const cards = {}; $$('[data-mk]', g).forEach((n) => { cards[n.dataset.side + ':' + n.dataset.mk] = n; });
    const out = [];
    $$('.mv', g).forEach((vEl) => {
      const v = ctx.find(vEl.dataset.mk); if (!v) return;
      links(v).forEach((l, li) => {
        const sk = l.other.job_id + '|' + l.other.rel, sEl = cards['s:' + sk]; if (!sEl) return;
        const s = ctx.find(sk), si = s ? links(s).findIndex((x) => x.pair === l.pair) : 0, sn = s ? links(s).length : 1;
        const a = vEl.getBoundingClientRect(), b = sEl.getBoundingClientRect();
        const x1 = a.right - gr.left, y1 = a.top - gr.top + a.height * (li + 1) / (links(v).length + 1), x2 = b.left - gr.left, y2 = b.top - gr.top + b.height * ((si < 0 ? 0 : si) + 1) / (sn + 1), xm = (x1 + x2) / 2;
        const cls = ['ln', D().pc(l.group), l.locked ? 'lock' : '', l.drift_flag ? 'drift' : ''].filter(Boolean).join(' ');
        const lbl = x2 - x1 > 120 ? `<text class="lbl" x="${xm}" y="${(y1 + y2) / 2 - 6}" text-anchor="middle">${esc(D().off(l.offset_frames))} · ${Math.round(l.confidence * 100)}%${l.locked ? ' · manual' : ''}</text>` : '';
        out.push(`<g class="${D().pc(l.group)}"><path class="${cls}" d="M${x1} ${y1} C${xm} ${y1} ${xm} ${y2} ${x2} ${y2}"/><circle cx="${x1}" cy="${y1}" r="5" fill="var(--pc)" stroke="var(--surface)" stroke-width="2"/><circle cx="${x2}" cy="${y2}" r="5" fill="var(--pc)" stroke="var(--surface)" stroke-width="2"/>${lbl}</g>`);
      });
    });
    svg.innerHTML = out.join('');
  }

  /* ---- pairing ---- */
  async function pair(vk, ak, how) {
    if (S.ro) return toast('This page is read-only from here', 3000);
    const [vj, ...vr] = vk.split('|'), [aj, ...ar] = ak.split('|');
    try { await api('/sync/pair', { vjob: +vj, vrel: vr.join('|'), ajob: +aj, arel: ar.join('|') }); toast('Paired by hand: locked' + (how ? '' : '')); await ctx.reload(); }
    catch (e) { toast(e.message, 5000); }
  }
  const cardAt = (x, y, side) => { for (const el of document.elementsFromPoint(x, y)) { const c = el.closest && el.closest('[data-mk]'); if (c && host.contains(c) && c.dataset.side !== side) return c; } return null; };
  document.addEventListener('pointerdown', (e) => {
    const c = e.target.closest && e.target.closest('[data-mk]'); if (!c || !host || !host.contains(c) || e.button > 0 || e.target.closest('button')) return;
    drag = { c, x0: e.clientX, y0: e.clientY, on: false, side: c.dataset.side, over: null };
    const mv = (ev) => {
      if (!drag.on) { if (Math.hypot(ev.clientX - drag.x0, ev.clientY - drag.y0) < 5) return; drag.on = true; c.classList.add('drag'); document.body.classList.add('pairing'); }
      c.style.transform = `translate(${ev.clientX - drag.x0}px,${ev.clientY - drag.y0}px)`;
      const t = (c.style.pointerEvents = 'none', cardAt(ev.clientX, ev.clientY, drag.side)); c.style.pointerEvents = '';
      if (drag.over && drag.over !== t) drag.over.classList.remove('over'); drag.over = t; if (t) t.classList.add('over');
    };
    const up = async () => {
      removeEventListener('pointermove', mv); removeEventListener('pointerup', up); removeEventListener('pointercancel', up);
      const d = drag; drag = null; document.body.classList.remove('pairing'); c.classList.remove('drag'); c.style.transform = '';
      if (!d.on) return; d.over && d.over.classList.remove('over'); c.dataset.dragged = '1'; setTimeout(() => delete c.dataset.dragged, 50);
      if (d.over) { const v = d.side === 'v' ? c : d.over, a = d.side === 'v' ? d.over : c; await pair(v.dataset.mk, a.dataset.mk); }
    };
    addEventListener('pointermove', mv); addEventListener('pointerup', up); addEventListener('pointercancel', up);
  });
  const announce = (t) => { if (say) say.textContent = t; toast(t, 3500); };
  const sideList = (side) => $$(`[data-mk][data-side="${side}"]`, host);
  function cancelHold(msg) { if (!held) return; const f = $(`[data-mk="${CSS.escape(held)}"]`, host); if (f) f.classList.remove('held'); held = null; if (msg) announce(msg); }
  document.addEventListener('keydown', (e) => {
    const c = e.target.closest && e.target.closest('[data-mk]'); if (!c || !host || !host.contains(c)) return;
    if (e.target !== c) return;
    const side = c.dataset.side, nameOf = (el) => (el.querySelector('b') || {}).textContent || '';
    if (e.key === 'Escape' && held) { e.preventDefault(); e.stopPropagation(); cancelHold('Cancelled'); return; }
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      if (!held) { held = c.dataset.mk; c.classList.add('held'); announce(`Picked up ${nameOf(c)}. Arrow to the other side, press Enter to pair, Escape to cancel.`); return; }
      const h = $(`[data-mk="${CSS.escape(held)}"]`, host);
      if (!h || h.dataset.side === side) { cancelHold(); held = c.dataset.mk; c.classList.add('held'); announce(`Picked up ${nameOf(c)}.`); return; }
      const v = h.dataset.side === 'v' ? h.dataset.mk : c.dataset.mk, a = h.dataset.side === 'v' ? c.dataset.mk : h.dataset.mk; cancelHold(); pair(v, a); return;
    }
    if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    e.preventDefault();
    const mine = sideList(side), i = mine.indexOf(c);
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { const n = mine[i + (e.key === 'ArrowDown' ? 1 : -1)]; if (n) n.focus(); return; }
    const other = sideList(side === 'v' ? 's' : 'v'); if (!other.length) return;
    const cy = c.getBoundingClientRect().top, best = other.reduce((p, q) => (Math.abs(q.getBoundingClientRect().top - cy) < Math.abs(p.getBoundingClientRect().top - cy) ? q : p));
    best.focus();
  }, true);
  document.addEventListener('click', (e) => {
    if (!host || !host.contains(e.target)) return;
    const cp = e.target.closest('[data-cpair]'); if (cp) { pair(cp.dataset.v, cp.dataset.a); return; }
    const c = e.target.closest('[data-mk]'); if (!c || c.dataset.dragged || e.target.closest('button')) return;
    if (held) return;                                   /* while a card is held the keyboard decides */
    const cc = ctx.find(c.dataset.mk); if (cc) ctx.open(cc);
  });
  window.DITMatch = { paint };
})();
