'use strict';
/* Offload screen, live part (round 6: Offload and Live are one screen). The running job is shown big at the top: four tiles (progress, speed now, ETA, elapsed),
   one muted line for the rest, the phase steps and one card per disk. Finished jobs collapse to one line each with a Details toggle. Realtime progress comes
   over Server-Sent Events (/api/live/stream, 5 Hz); nothing here polls, writes or reads a disk. Reuses $, esc, fb, S, VIEWS from app.js (classic scripts share them).
   Pattern borrowed: queue-depth sparkline (creative-hub ui) as inline SVG; bars use the shared .bar rules of app.css. */
(() => {
  const PH = { copy: 'Copy', verify: 'Verify', mhl: 'MHL', metadata: 'Metadata', thumbs: 'Thumbnails', reports: 'Reports' };
  let es = null, last = null, lastAt = 0, down = false, raf = 0, frames = 0, sig = '';
  const open = new Set(), seenAt = new Map();
  const mbs = (v) => (v == null ? '-' : (+v >= 100 ? Math.round(v) : (+v).toFixed(1)) + ' MB/s');
  const dur = (s) => (s == null ? '-' : s < 90 ? Math.round(s) + ' s' : s < 5400 ? Math.floor(s / 60) + ' min ' + Math.round(s % 60) + ' s' : (s / 3600).toFixed(1) + ' h');
  /* the big-number tiles: m:ss with a small unit ("2:37 min", "59:59 min", "12:03 h"), tabular digits; the long words stay in dur() for sentences */
  const durC = (s) => { if (s == null) return '-'; s = Math.max(0, Math.round(s)); if (s < 60) return s + '<small>s</small>'; const p = (n) => String(n).padStart(2, '0'); return s < 3600 ? Math.floor(s / 60) + ':' + p(s % 60) + '<small>min</small>' : Math.floor(s / 3600) + ':' + p(Math.floor(s % 3600 / 60)) + '<small>h</small>'; };
  const durT = (s) => (s == null ? '-' : s < 60 ? Math.round(s) + ' s' : s < 3600 ? Math.floor(Math.round(s) / 60) + ':' + String(Math.round(s) % 60).padStart(2, '0') : Math.floor(s / 3600) + ' h ' + Math.floor(s % 3600 / 60) + ' min');
  const pct = (f) => Math.round((f || 0) * 100);
  const collapsed = () => { try { return !!(window.__sections && window.__sections.collapsed('running')); } catch (e) { return false; } };
  const CHV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';
  /* the one summary line of a collapsed running card: name, step, %, speed, ETA, and each copy drive with its state */
  function sumLine(j) {
    const dst = (j.dests || []).map((d) => `${d.role} ${d.name || ''} ${j.phase === 'verify' ? 'verifying ' + pct(d.of ? d.verified_bytes / d.of : 0) : 'writing ' + pct(d.of ? d.written / d.of : 0)}%`.trim()).join(' · ');
    return `${PH[j.phase] || j.phase || ''} · ${pct(j.overall)}% · ${mbs(j.mbs_now)} · ETA ${durT(j.eta)}${dst ? ' · ' + dst : ''}`;
  }
  const bar = (f, cls, label) => `<span class="bar ${cls || ''}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct(f)}" aria-label="${esc(label || 'Progress')}"><i style="width:${pct(f)}%"></i></span>`;
  function spark(series, peak) {
    const w = 180, h = 36, max = Math.max(peak || 0, ...series, 1);
    const pts = series.map((v, i) => `${(i / (series.length - 1) * w).toFixed(1)},${(h - 2 - v / max * (h - 4)).toFixed(1)}`).join(' ');
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="last 60 seconds"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`;
  }
  const big = (v) => (v == null ? '-' : (+v >= 100 ? Math.round(v) : (+v).toFixed(1)));
  const gb = (n) => { const u = n >= 1e12 ? [1e12, 'TB'] : n >= 1e9 ? [1e9, 'GB'] : [1e6, 'MB']; const x = n / u[0]; return (x < 10 ? x.toFixed(2) : x < 100 ? x.toFixed(1) : Math.round(x)) + ' ' + u[1]; };
  const tile = (label, val, unit, extra, cls) => `<div class="fg ${cls || ''}"><span class="fl">${label}</span><span class="fv">${val}${unit ? `<small>${unit}</small>` : ''}</span>${extra || ''}</div>`;
  const retryBtn = (id) => (S.ro ? '' : `<button class="btn pri" data-live-retry="${id}">Retry MHL</button>`);

  /* one card per disk; the drive's copy numbers (written, files verified, free after) sit in its own card */
  function diskHtml(d, dests, lim) {
    const isLim = !!lim && ((lim === "the card reader" && d.role === "src") || (lim === "Copy " + d.role && d.dir === "write") || (lim === "Copy " + d.role + " read-back" && d.dir === "read" && d.role !== "src"));
    const conn = [d.bus, d.fs].filter(Boolean).join(' · ') || 'unknown bus';
    const m = /^Copy (\w+)/.exec(d.label || ''), dest = m && (dests || []).find((x) => x.role === m[1]);
    const rb = /read-back/.test(d.label || '');
    const fold = dest ? (rb ? `<div class="small">${dest.verify_files} files verified</div>` : `<div class="small">${fb(dest.written)} of ${fb(dest.of)} written · free after: ${dest.free_after == null ? '-' : fb(dest.free_after)}</div>`) : '';
    return `<div class="dk ${d.slow ? "slow" : ""}${isLim ? " lim" : ""}"><div class="dkh"><b>${esc(d.label)}</b>${isLim ? "<span class=\"tag-lim\" title=\"This device limits the speed\">slowest</span>" : ""}<span class="muted small">${d.dir} · ${esc(conn)}</span></div>
      <div class="dkv"><span class="dkbig">${big(d.now)}<small>MB/s</small></span>${spark(d.series, d.peak)}</div>
      <div class="dkn"><span>avg <b>${mbs(d.avg)}</b></span><span>peak <b>${mbs(d.peak)}</b></span><span class="muted">${d.history_avg ? 'usual ' + mbs(d.history_avg) + ' (' + d.history_runs + ' jobs)' : 'no history yet'}</span></div>${fold}
      ${d.slow ? `<div class="note">Slower than this disk's usual ${mbs(d.history_avg)} (last ${d.history_runs} jobs).</div>` : ''}</div>`;
  }
  /* the worst moment gets the shortest words: one big line, one sentence, one big button */
  function mhlBlock(id, text, reason) {
    const m = /copy\s+([A-Z])\b/i.exec(text || '');
    return `<div class="note bad vd"><span><h4>Not safe to clear this card yet</h4>Copies are verified. ${m ? 'The MHL file for Copy ' + m[1].toUpperCase() + ' failed.' : esc(reason || 'The MHL file is missing or failed.')} Do not clear the card.<br><span class="small muted">Only the MHL is redone. Nothing is copied again.</span></span>${retryBtn(id)}</div>`;
  }
  function verdictHtml(j) {
    const fin = j.verdict; if (!fin) return '';
    if (j.state === 'mhl_error') return mhlBlock(j.job_id, fin.text);
    return `<div class="note ${fin.kind === 'safe' ? 'ok' : 'bad'} vd"><span><b>${fin.kind === 'safe' ? 'Safe to eject' : 'Attention'}</b> · ${esc(fin.text)}</span></div>`;
  }
  function bottleneck(b) {
    if (!b) return '';
    const m = /([\d.]+)\s*MB\/s\s*$/.exec(b.text || '');
    return `<div class="note bn">${b.limiter && m ? `Slowest drive: ${esc(b.limiter)} (${esc(m[1])} MB/s)` : esc(b.text)}</div>`;
  }
  function jobHtml(j) {
    const fin = j.verdict, f = j.file || {}, dt = j.data || {};
    const phases = (j.phases || []).map((p) => `<div class="ph ${p.state} ${p.key === j.phase ? 'cur' : ''}"><span class="pn">${PH[p.key]}</span>${bar(p.frac, p.state === 'skipped' ? 'idle' : '', PH[p.key] + ' progress')}<span class="small muted pv">${p.state === 'skipped' ? 'skipped' : p.mbs != null && p.state === 'active' ? mbs(p.mbs) + (p.eta != null ? ' · ' + dur(p.eta) : '') : p.state === 'done' ? dur(p.elapsed) : ''}</span></div>`).join('');
    const mute = [['Average', mbs(j.mbs_avg)], ['Data rate', dt.gb_per_min != null ? dt.gb_per_min + ' GB/min' : null], ['Files done', j.files.done + ' of ' + j.files.total], ['Clip bitrate', dt.clip_bitrate_mbps ? dt.clip_bitrate_mbps + ' Mbit/s' : null], ['Limited by', j.bottleneck && j.bottleneck.limiter ? j.bottleneck.limiter.replace(/^the /, '') + ' (' + mbs(j.bottleneck.mbs) + ')' : null]].filter((x) => x[1] != null).map(([l, v]) => `<span>${l} <b>${v}</b></span>`).join('');
    const card = ((S.st && S.st.cards) || []).find((c) => c.job_id === j.job_id), cl = camLetter(j.card);
    const col = !fin && collapsed();
    const sw = `${cl ? `<i class="sw lg cam-${cl}" title="Camera ${cl}"></i>` : ''}`;
    return `<section class="panel lv ${fin ? (fin.kind === 'safe' ? 'fin-ok' : 'fin-bad') : ''}${col ? ' is-col' : ''}" data-job="${j.job_id}"${cl ? ` data-cam="${cl}"` : ''}>${verdictHtml(j)}
      <div class="lvh">${fin ? '' : `<button type="button" class="lv-t" data-lv-toggle aria-expanded="${!col}" aria-label="${col ? 'Show' : 'Hide'} the details of ${esc(j.card || 'job ' + j.job_id)}" title="${col ? 'Show' : 'Hide'}">${CHV}</button>`}<h3>${sw}<span class="lv-name">${esc(j.card || 'Job ' + j.job_id)}</span> <span class="chip">${esc(PH[j.phase] || j.phase || '')}</span>${j.paused ? '<span class="chip warn">paused</span>' : ''}</h3>${col ? `<span class="lv-sum" title="${esc(sumLine(j))}">${esc(sumLine(j))}</span>` : ''}</div>
      ${card && window.DITFolders ? DITFolders.cardLine(card) : ''}${card && card.detected ? detectedHtml(card.detected) : ''}${framesHtml(j)}
      <div class="numbers"><div class="tiles">${tile('Progress', pct(j.overall) + '<small>%</small>', '', bar(j.overall, '', 'Offload progress') + `<span class="fs">${gb(j.bytes.done)} of ${gb(j.bytes.total)}</span>`, 'hero')}${tile('Speed now', big(j.mbs_now), 'MB/s')}${tile('ETA', durC(j.eta), '', '', 'hero')}${tile('Elapsed', durC(j.elapsed))}</div>
      <div class="muteline">${mute}</div>
      ${f.name ? `<div class="small cf">Now copying file ${f.idx} of ${f.of} <span class="mono">${esc(f.name)}</span> ${bar(f.size ? f.done / f.size : 0, '', 'Current file')}</div>` : ''}</div>
      <div class="phases">${phases}</div>
      <div class="dks">${(j.disks || []).map((d) => diskHtml(d, j.dests, j.bottleneck && j.bottleneck.limiter)).join('')}</div></section>`;
  }
  /* the latest frames of the job: the thumbnails of its newest clips, once the Thumbnails step has made them (nothing is shown before). One fetch per job and phase. */
  const FR = new Map();
  function framesHtml(j) {
    const ready = j.verdict || j.phase === 'thumbs' || j.phase === 'reports', k = j.job_id + '|' + (j.verdict ? 'f' : j.phase), cur = FR.get(j.job_id);
    if (ready && (!cur || cur.k !== k) && !(cur && cur.busy)) {
      FR.set(j.job_id, { k, busy: true, list: cur ? cur.list : [] });
      api('/library?q=&limit=20000&job=' + j.job_id).then((r) => { FR.set(j.job_id, { k, busy: false, list: r.clips.filter((c) => c.job_id === j.job_id && c.kind !== 'sound' && c.thumb).slice(-5) }); sig = ''; schedule(); }).catch(() => FR.set(j.job_id, { k, busy: false, list: [] }));
    }
    const l = cur && cur.list || [];
    return l.length ? `<div class="frames" aria-label="Latest frames from this card">${l.map((c) => `<figure><img alt="" loading="lazy" src="/api/thumb/${c.job_id}/${encodeURIComponent(c.rel)}"><figcaption>${esc((c.name || c.rel).split('/').pop())}</figcaption></figure>`).join('')}</div>` : '';
  }
  /* a finished job: one line, "Details" opens the full view */
  function finLine(j) {
    const fin = j.verdict || {}, ok = fin.kind === 'safe', id = j.job_id;
    if (!seenAt.has(id)) seenAt.set(id, Date.now());
    const ago = KIT.ago(new Date(seenAt.get(id)).toISOString());
    const word = ok ? 'Verified, safe to eject' : j.state === 'mhl_error' ? 'Not safe to clear: MHL failed' : 'Needs attention';
    return `<div class="fin1 ${ok ? 'ok' : 'bad'}" data-fin="${id}"><b>${esc(j.card || 'Job ' + id)}</b><span class="v">${ok ? CHECK.replace('<svg ', '<svg width="16" height="16" style="vertical-align:-2px;margin-right:4px" ') : ''}${word}</span><span class="grow muted small">${esc(ago)}</span>${!ok && j.state === 'mhl_error' ? retryBtn(id) : ''}<button class="btn ghost" data-fin-toggle="${id}" aria-expanded="${open.has(id)}">${open.has(id) ? 'Hide details' : 'Details'}</button></div>${open.has(id) ? jobHtml(j) : ''}`;
  }
  function needsHtml(list) {
    if (!list || !list.length) return '';
    return `<h2 class="sec">Needs you</h2>${list.map((x) => `<section class="panel lv fin-bad">${mhlBlock(x.id, x.reason || '', 'The MHL file is missing or failed its check.').replace('class="note bad vd"', 'class="note bad vd" data-need="' + x.id + '"')}<div class="small muted">${esc(x.card_label || x.source_name)} (job ${x.id})</div></section>`).join('')}`;
  }
  function peerHtml(p) {
    if (!p) return '';
    const live = p.live || [], old = down || p.age_s > 15;
    return `<h2 class="sec">The other Mac (read only)</h2><section class="panel">${old ? `<div class="note">Link down. Last seen ${dur(p.age_s)} ago.</div>` : ''}
      ${live.length ? live.map((x) => `<div><b>${esc(x.card || 'job ' + x.job_id)}</b> <span class="chip">${esc(x.phase || '')}</span> ${bar(x.overall, '', 'Offload on the other Mac')}<span class="small">${pct(x.overall)}% · ${mbs(x.mbs_now)} · ETA ${x.eta == null ? '-' : dur(x.eta)}</span>
        ${x.bottleneck ? `<div class="small muted">${esc(x.bottleneck)}</div>` : ''}</div>`).join('') : '<div class="muted">Nothing running on the other Mac' + (old ? ' (as last seen)' : '') + '.</div>'}</section>`;
  }
  function paint() {
    raf = 0;
    const m = $('#livemain'); if (!m || !last || document.hidden) return;
    if (document.body.classList.contains('sorting')) return;          /* a section is being dragged: do not rebuild it under the pointer; repaint() runs when it is dropped */
    const d = last, q = d.queue || [], run = d.jobs || [];
    const fin = (d.finished || []).slice(0, 3);
    const ae = document.activeElement, fk = ae && m.contains(ae) ? (ae.hasAttribute('data-lv-toggle') ? '[data-lv-toggle]' : ae.hasAttribute('data-pin-go') ? '[data-pin-go]' : ae.matches('.sgrip') && ae.closest('[data-sec]') ? '.sgrip@' + ae.closest('[data-sec]').dataset.sec : '') : '';
    const j0 = run[0], pin = j0 ? `<div class="lv-pin" data-pin><div class="lv-pin-in" data-pin-go role="button" tabindex="0" ${pinOn ? '' : 'hidden'} aria-label="Running offload ${esc(j0.card || '')}${run.length > 1 ? ' and ' + (run.length - 1) + ' more' : ''}. Press to go to the panel"><b>${esc(j0.card || 'Job ' + j0.job_id)}</b><span>${esc(sumLine(j0))}${run.length > 1 ? ' · +' + (run.length - 1) + ' more' : ''}</span></div></div>` : '';
    m.innerHTML = `${down && !S.down ? '<div class="note bad">Live link lost. Reconnecting...</div>' : ''}${pin}
      ${run.length ? run.map(jobHtml).join('') : '<div class="muted" id="idle">No offload running.</div>'}
      ${needsHtml((d.needs || []).filter((n) => !(d.finished || []).some((f) => f.job_id === n.id && f.state === 'mhl_error')))}
      ${q.length ? `<h2 class="sec">Waiting</h2>${q.map((x) => `<div class="qline"><b>${esc(x.card_label || x.source_name)}</b><span>${esc(x.state)}${x.reason ? ' · ' + esc(x.reason) : ''}</span><span class="grow"></span><span class="muted">${fb(x.total_bytes)}</span></div>`).join('')}` : ''}
      ${fin.length ? `<h2 class="sec">Just finished</h2>${fin.map(finLine).join('')}` : ''}${peerHtml(d.peer)}`;
    if (fk) {                                                          /* the rebuilt page lost the focus: give it back to the same control */
      const [sel, sec] = fk.split('@'); const t = sec ? document.querySelector(`[data-sec="${sec}"] ${sel}`) : m.querySelector(sel) || document.querySelector(sel);
      if (t) t.focus({ preventScroll: true });
    }
    pinCheck();
  }
  /* the compact pinned version: shown only while the running panel is scrolled out of sight above the header; zero height, so showing or hiding it moves nothing */
  let pinOn = false;
  function pinCheck() {
    const el = document.querySelector('[data-pin-go]'); if (!el) return;
    const lv = document.querySelector('#livemain section.lv:not(.fin-ok):not(.fin-bad)'); if (!lv) return;
    const cs = getComputedStyle(document.documentElement), top = (parseFloat(cs.getPropertyValue('--hdr-h')) || 60) + (parseFloat(cs.getPropertyValue('--bars-h')) || 0);
    const on = lv.getBoundingClientRect().bottom < top + 6;
    if (on !== pinOn) { pinOn = on; el.hidden = !on; }
  }
  let pinRaf = 0;
  addEventListener('scroll', () => { if (!pinRaf) pinRaf = requestAnimationFrame(() => { pinRaf = 0; pinCheck(); }); }, { passive: true });
  addEventListener('resize', () => pinCheck());
  const schedule = () => { if (!raf) raf = requestAnimationFrame(paint); };
  function tick() {
    const t = $('#pulse-t'), p = $('#pulse'); if (!t) return;
    const s = Math.round((Date.now() - lastAt) / 1000);
    p.classList.toggle('off', down || !lastAt);
    t.textContent = down ? 'Reconnecting' : !lastAt ? 'Connecting' : s < 3 ? 'Updated just now' : 'Updated ' + s + ' s ago';
  }
  setInterval(tick, 1000);
  /* a hidden tab closes the stream (the server stops building 5 snapshots a second for nobody) and animations pause; showing it again reconnects */
  const hz = () => (document.documentElement.classList.contains('powersaver') ? 1 : 5);
  let hzUsed = 5, wasOn = false;
  document.addEventListener('visibilitychange', () => {
    document.documentElement.classList.toggle('tab-hidden', document.hidden);
    if (document.hidden) { if (es) { es.close(); es = null; } return; }
    if (wasOn) connect();
    sig = ''; schedule();
  });
  /* Power saver turning on or off changes the rate: reconnect once */
  new MutationObserver(() => { if (es && !document.hidden && hz() !== hzUsed) connect(); }).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
  function connect() {
    if (es) es.close();
    wasOn = true; if (document.hidden) { es = null; return; }
    hzUsed = hz(); es = new EventSource('/api/live/stream?hz=' + hzUsed);
    es.onmessage = (e) => {
      try {
        const d = JSON.parse(e.data); if (d.dailies !== undefined && typeof DITQueue !== 'undefined') DITQueue.live(d.dailies); lastAt = Date.now(); down = false; frames++; tick();
        const s = JSON.stringify(Object.assign({}, d, { t: 0 })) + [...open].join(); if (s === sig && last) return;
        sig = s; last = d; schedule();
      } catch (_) {}
    };
    es.onerror = () => { down = true; sig = ''; tick(); schedule(); };
  }
  function mount() { if (!es || es.readyState === 2) connect(); sig = ''; if (last) paint(); tick(); }
  window.__live = {
    mount, frames: () => frames, repaint: () => { sig = ''; schedule(); },
    shownIds: () => (last ? (last.finished || []).slice(0, 3).map((f) => f.job_id) : []),
    feed: (d) => { if (es) { es.close(); es = null; } last = d; lastAt = Date.now(); down = false; sig = ''; paint(); tick(); },
  };
  document.addEventListener('keydown', (e) => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('[data-pin-go]')) { e.preventDefault(); e.target.click(); } });
  document.addEventListener('click', async (e) => {
    const lt = e.target.closest && e.target.closest('[data-lv-toggle]');
    if (lt) { if (window.__sections) window.__sections.setCollapsed('running', !collapsed()); sig = ''; paint(); return; }
    const pg = e.target.closest && e.target.closest('[data-pin-go]');
    if (pg) { const lv = document.querySelector('#livemain section.lv:not(.fin-ok):not(.fin-bad)'); if (lv) lv.scrollIntoView({ block: 'start' }); return; }
    const t = e.target.closest && e.target.closest('[data-fin-toggle]');
    if (t) { const id = +t.dataset.finToggle; open.has(id) ? open.delete(id) : open.add(id); sig = ''; paint(); return; }
    const b = e.target.closest && e.target.closest('[data-live-retry]'); if (!b) return;
    b.disabled = true; b.textContent = 'Retrying the MHL...';
    try { await api('/job/' + b.dataset.liveRetry + '/retry', {}); toast('MHL retry started'); } catch (er) { b.disabled = false; b.textContent = 'Retry MHL'; toast(er.message, 5000); }
  });
  /* "live" is no longer a page of its own: asking for it opens Offload */
  if (typeof VIEWS !== 'undefined') VIEWS.live = () => show('offload');
})();
