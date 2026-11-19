'use strict';
/* Live screen, the pure render helpers (phone companion phase 1: split out of live.js so the desktop page and the phone page /m draw the SAME tiles, bars,
   phases, disk cards and verdict banners). Nothing here touches the DOM, the network or any state: every function takes a job (or a piece of one) and returns an HTML string.
   Needs the globals esc and fb (app.js on the desktop page, m-shim.js on the phone page). Classic script; exports window.LiveRender.
   The desktop calls with no options and gets the same markup it always had. The phone passes options:
     ro      true: no action buttons (the phone is read-only in phase 1)   roNote  one sentence shown instead of a button when ro
     dash    the text for an unknown value (desktop '-', phone an em dash)  labels  {progress, speed, eta, elapsed} tile labels
     eta     'about' for the Drive+ wording "about 6 min" (/ C13)
     age     seconds since the last live frame: over 10 s a live rate or ETA is unknown, over 90 s every number is unknown (line 4; never the old number, never 0). */
(() => {
  const PH = { copy: 'Copy', verify: 'Verify', mhl: 'MHL', metadata: 'Metadata', thumbs: 'Thumbnails', reports: 'Reports' };
  const fmt = (dash) => ({
    mbs: (v) => (v == null ? dash : (+v >= 100 ? Math.round(v) : (+v).toFixed(1)) + ' MB/s'),
    dur: (s) => (s == null ? dash : s < 90 ? Math.round(s) + ' s' : s < 5400 ? Math.floor(s / 60) + ' min ' + Math.round(s % 60) + ' s' : (s / 3600).toFixed(1) + ' h'),
    big: (v) => (v == null ? dash : (+v >= 100 ? Math.round(v) : (+v).toFixed(1))),
  });
  const DEF = fmt('-');
  const { mbs, dur, big } = DEF;
  const about = (s, dash) => (s == null ? dash : s < 90 ? 'about ' + Math.round(s) + ' s' : 'about ' + Math.round(s / 60) + ' min');
  const pct = (f) => Math.round((f || 0) * 100);
  /* a progress bar a screen reader can read; frac null = unknown: an empty bar with no value (never 0 %) */
  const bar = (f, cls, label) => (f == null
    ? `<span class="bar idle" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-label="${esc(label || 'Progress')}"><i style="width:0%"></i></span>`
    : `<span class="bar ${cls || ''}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct(f)}" aria-label="${esc(label || 'Progress')}"><i style="width:${pct(f)}%"></i></span>`);
  function spark(series, peak) {
    const w = 180, h = 36, max = Math.max(peak || 0, ...series, 1);
    const pts = series.map((v, i) => `${(i / (series.length - 1) * w).toFixed(1)},${(h - 2 - v / max * (h - 4)).toFixed(1)}`).join(' ');
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="last 60 seconds"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`;
  }
  const gb = (n) => { const u = n >= 1e12 ? [1e12, 'TB'] : n >= 1e9 ? [1e9, 'GB'] : [1e6, 'MB']; const x = n / u[0]; return (x < 10 ? x.toFixed(2) : x < 100 ? x.toFixed(1) : Math.round(x)) + ' ' + u[1]; };
  const tile = (label, val, unit, extra, cls) => `<div class="fg ${cls || ''}"><span class="fl">${label}</span><span class="fv">${val}${unit ? `<small>${unit}</small>` : ''}</span>${extra || ''}</div>`;
  const retryBtn = (id, o) => (o.ro ? '' : `<button class="btn pri" data-live-retry="${id}">Retry MHL</button>`);
  const stale = (o) => { const a = o.age || 0; return { rate: a > 10, all: a > 90 }; };

  /* the four tiles in the order of progress, speed, time left, elapsed */
  function tilesHtml(j, o = {}) {
    const dash = o.dash || '-', F = o.dash ? fmt(o.dash) : DEF, st = stale(o), L = Object.assign({ progress: 'Progress', speed: 'Speed now', eta: 'ETA', elapsed: 'Elapsed' }, o.labels || {});
    const etaTxt = st.rate || st.all || j.eta == null ? dash : (o.eta === 'about' ? about(j.eta, dash) : F.dur(j.eta));
    return `<div class="tiles">${tile(L.progress, st.all ? dash : pct(j.overall) + '<small>%</small>', '', bar(st.all ? null : j.overall, '', 'Offload progress') + `<span class="fs">${st.all ? dash : gb(j.bytes.done) + ' of ' + gb(j.bytes.total)}</span>`, 'hero')}${tile(L.speed, st.rate || st.all ? dash : F.big(j.mbs_now), st.rate || st.all ? '' : 'MB/s')}${tile(L.eta, etaTxt, '', '', 'hero')}${tile(L.elapsed, st.all ? dash : F.dur(j.elapsed))}</div>`;
  }
  /* the one muted line: only the values that are known */
  function muteHtml(j, o = {}) {
    const F = o.dash ? fmt(o.dash) : DEF, dt = j.data || {}, st = stale(o);
    if (st.all) return '';
    return [['Average', F.mbs(j.mbs_avg)], ['Data rate', dt.gb_per_min != null ? dt.gb_per_min + ' GB/min' : null], ['Files', j.files.done + ' of ' + j.files.total], ['Clip bitrate', dt.clip_bitrate_mbps ? dt.clip_bitrate_mbps + ' Mbit/s' : null]]
      .filter((x) => x[1] != null && !(st.rate && x[0] === 'Average')).map(([l, v]) => `<span>${l} <b>${v}</b></span>`).join('');
  }
  function phasesHtml(j, o = {}) {
    const F = o.dash ? fmt(o.dash) : DEF;
    return (j.phases || []).map((p) => `<div class="ph ${p.state} ${p.key === j.phase ? 'cur' : ''}"><span class="pn">${PH[p.key]}</span>${bar(p.frac, p.state === 'skipped' ? 'idle' : '', PH[p.key] + ' progress')}<span class="small muted pv">${p.state === 'skipped' ? 'skipped' : p.mbs != null && p.state === 'active' ? F.mbs(p.mbs) + (p.eta != null ? ' · ' + F.dur(p.eta) : '') : p.state === 'done' ? F.dur(p.elapsed) : ''}</span></div>`).join('');
  }
  /* one card per disk; the drive's copy numbers (written, files verified, free after) sit in its own card */
  function diskHtml(d, dests, o = {}) {
    const F = o.dash ? fmt(o.dash) : DEF, dash = o.dash || '-', st = stale(o);
    const conn = [d.bus, d.fs].filter(Boolean).join(' · ') || 'unknown bus';
    const m = /^Copy (\w+)/.exec(d.label || ''), dest = m && (dests || []).find((x) => x.role === m[1]);
    const rb = /read-back/.test(d.label || '');
    const fold = dest ? (rb ? `<div class="small">${dest.verify_files} files verified</div>` : `<div class="small">${fb(dest.written)} of ${fb(dest.of)} written · free after: ${dest.free_after == null || st.all ? dash : fb(dest.free_after)}</div>`) : '';
    return `<div class="dk ${d.slow ? 'slow' : ''}"><div class="dkh"><b>${esc(d.label)}</b><span class="muted small">${d.dir} · ${esc(conn)}</span></div>
      <div class="dkv"><span class="dkbig">${st.rate || st.all ? dash : F.big(d.now)}<small>${st.rate || st.all ? '' : 'MB/s'}</small></span>${spark(d.series, d.peak)}</div>
      <div class="dkn"><span>avg <b>${F.mbs(d.avg)}</b></span><span>peak <b>${F.mbs(d.peak)}</b></span><span class="muted">${d.history_avg ? 'usual ' + F.mbs(d.history_avg) + ' (' + d.history_runs + ' jobs)' : 'no history yet'}</span></div>${fold}
      ${d.slow ? `<div class="note">Slower than this disk's usual ${F.mbs(d.history_avg)} (last ${d.history_runs} jobs).</div>` : ''}</div>`;
  }
  /* the worst moment gets the shortest words: one big line, one sentence, one big button (read-only: the sentence says where to do it) */
  function mhlBlock(id, text, reason, o = {}) {
    const m = /copy\s+([A-Z])\b/i.exec(text || '');
    return `<div class="note bad vd"><span><h4>Not safe to clear this card yet</h4>Copies are verified. ${m ? 'The MHL file for Copy ' + m[1].toUpperCase() + ' failed.' : esc(reason || 'The MHL file is missing or failed.')} Do not clear the card.<br><span class="small muted">${o.ro && o.roNote ? esc(o.roNote) : 'Only the MHL is redone. Nothing is copied again.'}</span></span>${retryBtn(id, o)}</div>`;
  }
  function verdictHtml(j, o = {}) {
    const fin = j.verdict; if (!fin) return '';
    if (j.state === 'mhl_error') return mhlBlock(j.job_id, fin.text, '', o);
    return `<div class="note ${fin.kind === 'safe' ? 'ok' : 'bad'} vd"><span><b>${fin.kind === 'safe' ? 'Safe to eject' : 'Attention'}</b> · ${esc(fin.text)}</span></div>`;
  }
  function bottleneck(b) {
    if (!b) return '';
    const m = /([\d.]+)\s*MB\/s\s*$/.exec(b.text || '');
    return `<div class="note bn">${b.limiter && m ? `Slowest drive: ${esc(b.limiter)} (${esc(m[1])} MB/s)` : esc(b.text)}</div>`;
  }
  /* the whole running-job panel of the desktop page. o.cam: camera letter, o.detected / o.frames: ready-made HTML the page supplies (they need page state) */
  function jobHtml(j, o = {}) {
    const fin = j.verdict, f = j.file || {}, cl = o.cam || '';
    return `<section class="panel lv ${fin ? (fin.kind === 'safe' ? 'fin-ok' : 'fin-bad') : ''}" data-job="${j.job_id}"${cl ? ` data-cam="${cl}"` : ''}>${verdictHtml(j, o)}
      <div class="lvh"><h3>${cl ? `<i class="sw lg cam-${cl}" title="Camera ${cl}"></i>` : ''}${esc(j.card || 'Job ' + j.job_id)} <span class="chip">${esc(PH[j.phase] || j.phase || '')}</span>${j.paused ? '<span class="chip warn">paused</span>' : ''}</h3></div>
      ${o.detected || ''}${o.frames || ''}
      <div class="numbers">${tilesHtml(j, o)}
      <div class="muteline">${muteHtml(j, o)}</div>
      ${bottleneck(j.bottleneck)}
      ${f.name ? `<div class="small cf">file ${f.idx} of ${f.of} <span class="mono">${esc(f.name)}</span> ${bar(f.size ? f.done / f.size : 0, '', 'Current file')}</div>` : ''}</div>
      <div class="phases">${phasesHtml(j, o)}</div>
      <div class="dks">${(j.disks || []).map((d) => diskHtml(d, j.dests, o)).join('')}</div></section>`;
  }
  /* a finished job: one line; o.ago is its age text, o.open whether its details are shown (o.body is then the job html) */
  function finLineHtml(j, o = {}) {
    const fin = j.verdict || {}, ok = fin.kind === 'safe', id = j.job_id, open = !!o.open;
    const word = ok ? 'Verified, safe to eject' : j.state === 'mhl_error' ? 'Not safe to clear: MHL failed' : 'Needs attention';
    return `<div class="fin1 ${ok ? 'ok' : 'bad'}" data-fin="${id}"><b>${esc(j.card || 'Job ' + id)}</b><span class="v">${ok ? CHECK.replace('<svg ', '<svg width="16" height="16" style="vertical-align:-2px;margin-right:4px" ') : ''}${word}</span><span class="grow muted small">${esc(o.ago || '')}</span>${!ok && j.state === 'mhl_error' ? retryBtn(id, o) : ''}<button class="btn ghost" data-fin-toggle="${id}" aria-expanded="${open}">${open ? 'Hide details' : 'Details'}</button></div>${open ? (o.body || '') : ''}`;
  }
  function needsHtml(list, o = {}) {
    if (!list || !list.length) return '';
    return `<h2 class="sec">Needs you</h2>${list.map((x) => `<section class="panel lv fin-bad">${mhlBlock(x.id, x.reason || '', 'The MHL file is missing or failed its check.', o).replace('class="note bad vd"', 'class="note bad vd" data-need="' + x.id + '"')}<div class="small muted">${esc(x.card_label || x.source_name)} (job ${x.id})</div></section>`).join('')}`;
  }
  function queueHtml(q) {
    return q && q.length ? `<h2 class="sec">Waiting</h2>${q.map((x) => `<div class="qline"><b>${esc(x.card_label || x.source_name)}</b><span>${esc(x.state)}${x.reason ? ' · ' + esc(x.reason) : ''}</span><span class="grow"></span><span class="muted">${fb(x.total_bytes)}</span></div>`).join('')}` : '';
  }
  /* the other Mac: o.down is the page's own link state */
  function peerHtml(p, o = {}) {
    if (!p) return '';
    const live = p.live || [], old = !!o.down || p.age_s > 15;
    return `<h2 class="sec">The other Mac (read only)</h2><section class="panel">${old ? `<div class="note">Link down. Last seen ${dur(p.age_s)} ago.</div>` : ''}
      ${live.length ? live.map((x) => `<div><b>${esc(x.card || 'job ' + x.job_id)}</b> <span class="chip">${esc(x.phase || '')}</span> ${bar(x.overall, '', 'Offload on the other Mac')}<span class="small">${pct(x.overall)}% · ${mbs(x.mbs_now)} · ETA ${x.eta == null ? '-' : dur(x.eta)}</span>
        ${x.bottleneck ? `<div class="small muted">${esc(x.bottleneck)}</div>` : ''}</div>`).join('') : '<div class="muted">Nothing running on the other Mac' + (old ? ' (as last seen)' : '') + '.</div>'}</section>`;
  }
  window.LiveRender = { PH, fmt, mbs, dur, about, big, gb, pct, bar, spark, tile, tilesHtml, muteHtml, phasesHtml, diskHtml, mhlBlock, verdictHtml, bottleneck, jobHtml, finLineHtml, needsHtml, queueHtml, peerHtml };
})();
