'use strict';
/* Live tab: realtime progress over Server-Sent Events (/api/live/stream, 5 Hz). Nothing here polls, writes or reads a disk: the
   server sends what the copy engine already counts. Reuses $, esc, fb, VIEWS from app.js (classic scripts share them).
   Pattern borrowed: queue-depth sparkline (creative-hub ui) as inline SVG; bars use the shared .bar rules of app.css. */
(() => {
  const PH = { copy: 'Copy', verify: 'Verify', mhl: 'MHL', metadata: 'Metadata', thumbs: 'Thumbnails', reports: 'Reports' };
  let es = null, last = null, lastAt = 0, down = false, raf = 0, frames = 0;
  const mbs = (v) => (v == null ? '-' : (+v >= 100 ? Math.round(v) : (+v).toFixed(1)) + ' MB/s');
  const dur = (s) => (s == null ? '-' : s < 90 ? Math.round(s) + ' s' : s < 5400 ? Math.floor(s / 60) + ' min ' + Math.round(s % 60) + ' s' : (s / 3600).toFixed(1) + ' h');
  const pct = (f) => Math.round((f || 0) * 100);
  const bar = (f, cls) => `<span class="bar ${cls || ''}"><i style="width:${pct(f)}%"></i></span>`;
  function spark(series, peak) {
    const w = 180, h = 36, max = Math.max(peak || 0, ...series, 1);
    const pts = series.map((v, i) => `${(i / (series.length - 1) * w).toFixed(1)},${(h - 2 - v / max * (h - 4)).toFixed(1)}`).join(' ');
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="last 60 seconds"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5" vector-effect="non-scaling-stroke"/></svg>`;
  }
  const big = (v) => (v == null ? '-' : (+v >= 100 ? Math.round(v) : (+v).toFixed(1)));
  const dataPair = (b) => { const u = b.total >= 1e12 ? [1e12, 'TB'] : b.total >= 1e9 ? [1e9, 'GB'] : [1e6, 'MB']; const f = (n) => (n / u[0]).toFixed(n / u[0] < 10 ? 2 : 1); return [f(b.done) + ' / ' + f(b.total), u[1]]; };
  const fig = (label, val, unit, cls) => `<div class="fg ${cls || ''}"><span class="fl">${label}</span><span class="fv">${val}${unit ? `<small>${unit}</small>` : ''}</span></div>`;
  function diskHtml(d) {
    const conn = [d.bus, d.fs].filter(Boolean).join(' · ') || 'unknown bus';
    return `<div class="dk ${d.slow ? 'slow' : ''}"><div class="dkh"><b>${esc(d.label)}</b><span class="muted small">${d.dir} · ${esc(conn)}</span></div>
      <div class="dkv"><span class="dkbig">${big(d.now)}<small>MB/s</small></span>${spark(d.series, d.peak)}</div>
      <div class="dkn"><span>avg <b>${mbs(d.avg)}</b></span><span>peak <b>${mbs(d.peak)}</b></span><span class="muted">${d.history_avg ? 'usual ' + mbs(d.history_avg) + ' (' + d.history_runs + ' jobs)' : 'no history yet'}</span></div>
      ${d.slow ? `<div class="note">Slower than this disk's usual ${mbs(d.history_avg)} (last ${d.history_runs} jobs).</div>` : ''}</div>`;
  }
  function retryBtn(id) { return S.ro ? '' : `<button class="btn pri" data-live-retry="${id}">Retry MHL</button>`; }
  function jobHtml(j) {
    const fin = j.verdict, mhlErr = j.state === 'mhl_error';
    const head = fin ? `<div class="note ${fin.kind === 'safe' ? 'ok' : 'bad'} vd"><span><b>${mhlErr ? 'MHL error' : fin.kind === 'safe' ? 'Safe to eject' : 'Attention'}</b> · ${esc(fin.text)}${mhlErr ? '<br><span class="small">Both copies are verified byte for byte. Only the ASC MHL needs redoing; nothing is copied again. Do not clear the card yet.</span>' : ''}</span>${mhlErr ? retryBtn(j.job_id) : ''}</div>` : '';
    const f = j.file || {};
    const dests = (j.dests || []).map((d) => `<div class="cp"><div class="cph"><b>Copy ${esc(d.role)}</b><span class="muted small">${esc(d.name || '')}</span></div>${bar(d.frac)}
      <div class="cpn"><span>write <b>${mbs(d.write_dev_mbs)}</b></span><span>read-back <b>${mbs(d.verify_mbs)}</b></span></div><div class="small">${fb(d.written)} of ${fb(d.of)} · ${d.verify_files} files verified</div>
      <div class="small muted">free after: ${d.free_after == null ? '-' : fb(d.free_after)}</div></div>`).join('');
    const phases = (j.phases || []).map((p) => `<div class="ph ${p.state} ${p.key === j.phase ? 'cur' : ''}"><span class="pn">${PH[p.key]}</span>${bar(p.frac, p.state === 'skipped' ? 'idle' : '')}<span class="small muted pv">${p.state === 'skipped' ? 'skipped' : p.mbs != null && p.state === 'active' ? mbs(p.mbs) + (p.eta != null ? ' · ' + dur(p.eta) : '') : p.state === 'done' ? dur(p.elapsed) : ''}</span></div>`).join('');
    const dt = j.data || {};
    return `<section class="panel lv ${fin ? (fin.kind === 'safe' ? 'fin-ok' : 'fin-bad') : ''}">${head}
      <div class="lvh"><h3>${esc(j.card || 'Job ' + j.job_id)} <span class="chip">${esc(j.phase || '')}</span>${j.paused ? '<span class="chip warn">paused</span>' : ''}</h3>
        <div class="ovr">${bar(j.overall)}<b class="pct">${pct(j.overall)}%</b></div></div>
      <div class="figs">${fig('Speed now', big(j.mbs_now), 'MB/s', 'hero')}${fig('Average', big(j.mbs_avg), 'MB/s')}${fig('Data rate', dt.gb_per_min != null ? dt.gb_per_min : '-', 'GB/min')}${dt.clip_bitrate_mbps ? fig('Clips', dt.clip_bitrate_mbps, 'Mbit/s') : ''}
        ${fig('Elapsed', dur(j.elapsed))}${fig('ETA', j.eta == null ? '-' : dur(j.eta), '', 'hero')}${fig('Data', ...dataPair(j.bytes))}${fig('Files', j.files.done, '/ ' + j.files.total)}</div>
      ${j.bottleneck ? `<div class="note bn">${esc(j.bottleneck.text)}</div>` : ''}
      ${f.name ? `<div class="small cf">file ${f.idx} / ${f.of} <span class="mono">${esc(f.name)}</span> ${bar(f.size ? f.done / f.size : 0)}</div>` : ''}
      <div class="phases">${phases}</div><div class="copies">${dests}</div>
      <div class="dks">${(j.disks || []).map(diskHtml).join('')}</div></section>`;
  }
  function needsHtml(list) {
    if (!list || !list.length) return '';
    return `<h2 class="sec">Needs you</h2>${list.map((x) => `<section class="panel lv fin-bad"><div class="note bad vd"><span><b>MHL error</b> · ${esc(x.card_label || x.source_name)} (job ${x.id}) · ${esc(x.reason || 'both copies verified, the ASC MHL is missing or failed its check')}<br><span class="small">Only the MHL is redone; nothing is copied again.</span></span>${retryBtn(x.id)}</div></section>`).join('')}`;
  }
  function peerHtml(p) {
    if (!p) return '';
    const live = p.live || [];
    const old = down || p.age_s > 15;
    return `<h2 class="sec">The other Mac (read only)</h2><section class="panel">${old ? `<div class="note">Link down. Last seen ${dur(p.age_s)} ago.</div>` : ''}
      ${live.length ? live.map((x) => `<div><b>${esc(x.card || 'job ' + x.job_id)}</b> <span class="chip">${esc(x.phase || '')}</span> ${bar(x.overall)} <span class="small">${pct(x.overall)}% · ${mbs(x.mbs_now)} · ETA ${x.eta == null ? '-' : dur(x.eta)}</span>
        ${x.bottleneck ? `<div class="small muted">${esc(x.bottleneck)}</div>` : ''}</div>`).join('') : '<div class="muted">Nothing running on the other Mac' + (old ? ' (as last seen)' : '') + '.</div>'}</section>`;
  }
  function paint() {
    raf = 0;
    const m = $('#livemain'); if (!m || !last) return;
    const d = last, q = d.queue || [];
    const run = (d.jobs || []).map(jobHtml).join('');
    const fin = (d.finished || []).slice(0, 3).map(jobHtml).join('');
    m.innerHTML = `${down ? '<div class="note bad">Live link lost. Reconnecting...</div>' : ''}
      ${run || '<div class="muted">No offload running.</div>'}
      ${needsHtml((d.needs || []).filter((n) => !(d.finished || []).some((f) => f.job_id === n.id && f.state === 'mhl_error')))}
      ${q.length ? `<h2 class="sec">Queue</h2><table><tr><th>Job</th><th>Card</th><th>State</th><th>Size</th></tr>${q.map((x) => `<tr><td>${x.id}</td><td>${esc(x.card_label || x.source_name)}</td><td>${esc(x.state)}${x.reason ? ' · ' + esc(x.reason) : ''}</td><td>${fb(x.total_bytes)}</td></tr>`).join('')}</table>` : ''}
      ${fin ? `<h2 class="sec">Just finished</h2>${fin}` : ''}${peerHtml(d.peer)}`;
  }
  function connect() {
    if (es) es.close();
    es = new EventSource('/api/live/stream?hz=5');
    es.onmessage = (e) => { try { last = JSON.parse(e.data); lastAt = Date.now(); down = false; frames++; if (!raf) raf = requestAnimationFrame(paint); } catch (_) {} };
    es.onerror = () => { down = true; if (!raf) raf = requestAnimationFrame(paint); };
  }
  async function viewLive() {
    $('#main').innerHTML = '<div id="livemain"><div class="muted">Connecting...</div></div>';
    if (!es || es.readyState === 2) connect();
    if (last) paint();
  }
  window.__live = { frames: () => frames, feed: (d) => { if (es) { es.close(); es = null; } last = d; lastAt = Date.now(); down = false; paint(); } };
  document.addEventListener('click', async (e) => {
    const b = e.target.closest && e.target.closest('[data-live-retry]'); if (!b) return;
    b.disabled = true; b.textContent = 'Retrying the MHL...';
    try { await api('/job/' + b.dataset.liveRetry + '/retry', {}); toast('MHL retry started'); } catch (er) { b.disabled = false; b.textContent = 'Retry MHL'; toast(er.message, 5000); }
  });
  if (typeof VIEWS !== 'undefined') VIEWS.live = viewLive;
})();
