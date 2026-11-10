'use strict';
/* Calculator tab (round 6: a tab of its own, no separate page). Inputs on the left, one result card on the right (stacked on a phone, result first).
   Works offline: the figures are bundled with the app. The numbers you used last are remembered on this device. Uses $, esc, VIEWS from app.js. */
(() => {
  const KEY = 'dit-calc', FIELDS = { hours: 2, days: 1, card: 512, copies: 2, mbs: 400 };
  let lib = {}, cams = [], n = 0;
  const num = (v, d) => (v === '' || v == null || isNaN(+v) ? d : +v);
  const remembered = () => { try { return Object.assign({}, FIELDS, JSON.parse(localStorage.getItem(KEY) || '{}')); } catch (e) { return Object.assign({}, FIELDS); } };
  const remember = () => { try { const o = {}; Object.keys(FIELDS).forEach((k) => { const v = num($('#c-' + k).value); if (v != null) o[k] = v; }); localStorage.setItem(KEY, JSON.stringify(o)); } catch (e) {} };
  const hm = (min) => { min = Math.round(min); return min >= 60 ? Math.floor(min / 60) + ' h ' + (min % 60 ? (min % 60) + ' min' : '') : min + ' min'; };
  const sz = (gb) => (gb >= 1000 ? (gb / 1000).toFixed(gb >= 10000 ? 1 : 2).replace(/\.?0+$/, '') + ' TB' : Math.round(gb * 10) / 10 + ' GB');
  /* Option text for the "Codec, size, frame rate and setting" list. Built from every field that tells two rows apart (codec, profile, size, frame rate, setting such as 3:1 or Q5, bit depth, chroma);
     when two rows still read the same the data rate is added, and a true duplicate (same text, same data rate) is shown once. Published and verified figures carry no tag; an estimate says so.
     Rows are grouped by codec (one <optgroup> each): codec, then size large to small, then frame rate, then setting. Pure functions, no DOM: DITCalcLabels.build is what the tests call. */
  const tidy = (s) => String(s).replace(/_/g, ' ').replace(/\s+/g, ' ').trim();
  const fpsOf = (f) => (f == null || f === '' ? '' : String(+(+f).toFixed(3)) + ' fps');
  const resOf = (e) => (e.w && e.h ? e.w + '×' + e.h : e.resolution ? tidy(e.resolution).replace(/\s*x\s*/gi, '×') : '');
  const bitsOf = (e) => [e.bit_depth ? e.bit_depth + '-bit' : '', e.chroma ? String(e.chroma) : ''].filter(Boolean).join(' ');
  const rateOf = (e) => (e.mbps == null ? '' : (e.mbps >= 100 ? Math.round(e.mbps) : +(+e.mbps).toFixed(1)) + ' Mbit/s');
  const isEst = (e) => !e.verified && e.method !== 'published';
  const shortSetting = (s) => tidy(s).replace(/\s*\(.*$/, '');      // "Q5 (constant quality, content dependent)" -> "Q5"; the full words stay in the info line
  const baseParts = (e) => [e.codec + (e.profile ? ' ' + tidy(e.profile) : ''), resOf(e), fpsOf(e.fps), e.setting ? shortSetting(e.setting) : ''].filter(Boolean);
  const cmpRows = (a, b) => (a.codec || '').localeCompare(b.codec || '') || (b.w || 0) * (b.h || 0) - (a.w || 0) * (a.h || 0) || String(resOf(a)).localeCompare(String(resOf(b)), undefined, { numeric: true }) ||
    (a.fps || 0) - (b.fps || 0) || String(a.profile || '').localeCompare(String(b.profile || ''), undefined, { numeric: true }) || String(a.setting || '').localeCompare(String(b.setting || ''), undefined, { numeric: true }) ||
    (a.mbps || 0) - (b.mbps || 0);
  const infoOf = (e) => {
    const src = e.source ? String(e.source).replace(/^https?:\/\//, '').split('/')[0] : '';
    const how = e.verified ? 'Checked against a real recording.' : e.method === 'published' ? 'Published by the maker' + (e.evidence ? ' (' + tidy(e.evidence) + ').' : '.') : 'Estimate: scaled from a nearby format, not the maker\'s own number.';
    return how + (e.setting && shortSetting(e.setting) !== tidy(e.setting) ? ' Setting: ' + tidy(e.setting) + '.' : '') + (src ? ' Source: ' + src + '.' : '') + (e.note ? ' ' + e.note : '');
  };
  function buildLabels(rows) {
    const list = rows.slice().sort(cmpRows).map((e) => ({ e, parts: baseParts(e) }));
    const text = (x) => x.parts.join(' · ');
    const dupGroups = () => { const g = new Map(); list.forEach((x) => { const t = text(x); (g.get(t) || g.set(t, []).get(t)).push(x); }); return [...g.values()].filter((v) => v.length > 1); };
    dupGroups().forEach((v) => { if (new Set(v.map((x) => bitsOf(x.e))).size > 1) v.forEach((x) => bitsOf(x.e) && x.parts.push(bitsOf(x.e))); });
    dupGroups().forEach((v) => { if (new Set(v.map((x) => rateOf(x.e))).size > 1) v.forEach((x) => rateOf(x.e) && x.parts.push(rateOf(x.e))); });
    const seen = new Set(), keep = [];
    list.forEach((x) => { const k = text(x) + '|' + isEst(x.e) + '|' + x.e.mbps; if (!seen.has(k)) { seen.add(k); keep.push(x); } });
    /* anything that still collides (same text, different estimate flag or rate that could not be shown) gets its row number, so no two options are ever the same */
    const used = new Map();
    const groups = [];
    keep.forEach((x) => {
      let t = text(x) + (isEst(x.e) ? ' · ≈ estimate' : '');
      const c = (used.get(t) || 0) + 1; used.set(t, c); if (c > 1) t += ' · #' + c;
      const codec = x.e.codec || 'Other';
      let g = groups[groups.length - 1]; if (!g || g.codec !== codec) groups.push((g = { codec, items: [] }));
      g.items.push({ id: x.e.id, text: t, title: infoOf(x.e), est: isEst(x.e) });
    });
    return groups;
  }
  if (typeof window !== 'undefined') window.DITCalcLabels = { build: buildLabels, info: infoOf };
  const entryOptions = (rows) => buildLabels(rows).map((g) => `<optgroup label="${esc(g.codec)}">${g.items.map((o) => `<option value="${esc(o.id)}" title="${esc(o.title)}">${esc(o.text)}</option>`).join('')}</optgroup>`).join('');
  function camHtml(i) {
    const makers = [...new Set(cams.map((c) => c.maker))].sort();
    /* one 4-column grid (calc.css .g4): identity row, format row, size row, overrides row */
    return `<div class="cam" data-i="${i}"><div class="g4"><label class="f">Name<input class="f-label" value="Cam ${String.fromCharCode(65 + i)}"></label>
      <label class="f">Maker<select class="f-maker">${makers.map((m) => `<option>${esc(m)}</option>`).join('')}</select></label>
      <label class="f s2">Camera<select class="f-camera"></select></label>
      <label class="f s4">Codec, size, frame rate and setting<select class="f-entry"></select><small class="f-info muted"></small></label>
      <label class="f">Width<input class="f-w" type="number" inputmode="numeric" placeholder="from the row"></label><label class="f">Height<input class="f-h" type="number" inputmode="numeric" placeholder="from the row"></label>
      <label class="f">Frame rate<input class="f-fps" type="number" step="0.001" inputmode="decimal" placeholder="from the row"></label><label class="f">Audio channels<input class="f-audio" type="number" inputmode="numeric" value="2"></label>
      <label class="f">Hours (this camera)<input class="f-hours" type="number" step="0.25" inputmode="decimal" placeholder="the default"></label>
      <span class="hint">Leave blank to use the hours per day below.</span>
      ${i > 0 ? '<div class="f rm"><button type="button" class="btn ghost" data-c-rm>Remove camera</button></div>' : ''}</div></div>`;
  }
  function wire(el) {
    const mk = el.querySelector('.f-maker'), cm = el.querySelector('.f-camera'), en = el.querySelector('.f-entry'); let byId = {};
    const fillFmts = async () => {
      const j = await (await fetch('/api/calc/formats?camera=' + encodeURIComponent(cm.value))).json();
      byId = {}; j.formats.forEach((e) => (byId[e.id] = e));
      en.innerHTML = entryOptions(j.formats); showInfo(); calc();
    };
    const showInfo = () => { const e = byId[en.value], s = el.querySelector('.f-info'); if (s) s.textContent = e ? infoOf(e) : ''; };
    const fillCams = () => { cm.innerHTML = cams.filter((c) => c.maker === mk.value).map((c) => `<option value="${esc(c.family)}">${esc(c.family)}</option>`).join(''); fillFmts(); };
    mk.onchange = fillCams; cm.onchange = fillFmts; en.onchange = () => { showInfo(); calc(); };
    el.querySelectorAll('input').forEach((i) => (i.oninput = calc));
    fillCams();
  }
  function setup() {
    return [...document.querySelectorAll('#c-cams .cam')].map((c) => ({
      label: c.querySelector('.f-label').value, entry: c.querySelector('.f-entry').value, w: num(c.querySelector('.f-w').value), h: num(c.querySelector('.f-h').value),
      fps: num(c.querySelector('.f-fps').value), audio_ch: num(c.querySelector('.f-audio').value, 0), hours: num(c.querySelector('.f-hours').value, num($('#c-hours').value, 1)),
    })).map((c) => { Object.keys(c).forEach((k) => c[k] === undefined && delete c[k]); return c; });
  }
  let seq = 0;
  async function calc() {
    if (!$('#c-out')) return; const my = ++seq; remember();
    const body = { cameras: setup(), hours_per_day: num($('#c-hours').value, 1), days: num($('#c-days').value, 1), card_gb: num($('#c-card').value, 512), copies: num($('#c-copies').value, 2), drive_mbs: num($('#c-mbs').value, 0) };
    if (!body.cameras.length || body.cameras.some((c) => !c.entry)) return;
    let j; try { const r = await fetch('/api/calc/plan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); j = await r.json(); if (!r.ok) { if (my === seq) $('#c-out').innerHTML = `<div class="note bad">${esc(j.error || 'The calculation did not work.')}</div>`; return; } } catch (e) { if (my === seq) $('#c-out').innerHTML = '<div class="note bad">The calculation did not work.</div>'; return; }
    if (my !== seq) return;
    const mins = j.cameras.map((c) => c.card_minutes).filter((x) => x != null), cards = j.cameras.reduce((s, c) => s + Math.ceil(c.cards_day || 0), 0);
    const perDay = j.total_GB_day, lead = [mins.length ? [hm(Math.min(...mins)), 'per card'] : null, [String(cards), 'card' + (cards === 1 ? '' : 's') + ' for the day'], [sz(perDay), 'per copy']].filter(Boolean);
    const nm = (t) => `<td class="n">${t}</td>`;
    const rows = j.cameras.map((c) => `<tr><td>${esc(c.label)}</td>${nm(c.mbps)}${nm('<b>' + c.GB_min + '</b>')}${nm(c.GB_hour)}${nm(c.GB_day)}${nm(hm(c.card_minutes))}${nm(c.cards_day)}<td>${c.verified ? 'verified' : c.method === 'published' ? 'published' : '<span class="est">est.</span>'}</td></tr>`).join('');
    const th = (t, tip, cls) => `<th${cls ? ' class="' + cls + '"' : ''}${tip ? ' title="' + esc(tip) + '"' : ''}>${tip ? '<abbr title="' + esc(tip) + '">' + t + '</abbr>' : t}</th>`;
    $('#c-out').innerHTML = `<div class="big">${lead.map((l) => `<span><b>${esc(l[0])}</b>${esc(l[1])}</span>`).join('')}${mins.length > 1 ? '<small>Card time is the shortest of your cameras.</small>' : ''}</div>
      <div class="kvs"><span>Data rate, all cameras</span><b>${j.total_GB_min} GB/min · ${j.total_GB_hour} GB/h</b><span>Per shooting day</span><b>${j.total_GB_day} GB</b>
      ${j.days > 1 ? `<span>Whole shoot (${j.days} days)</span><b>${sz(j.total_GB_shoot)}</b>` : ''}<span>Space for ${j.copies} cop${j.copies === 1 ? 'y' : 'ies'}</span><b>${sz(j.space_needed_GB)}</b>
      ${j.offload_minutes_day != null ? `<span>Offload of one day at ${j.drive_mbs} MB/s</span><b>${hm(j.offload_minutes_day)}</b>` : ''}</div>
      `;
    const tb = $('#c-tbl'); if (!tb) return;
    tb.innerHTML = `<div class="tw"><table class="ct" data-rt="1"><tr>${th('Camera')}${th('<span class="u">Mbit/s</span>', 'Megabits per second', 'n')}${th('<span class="u">GB/min</span>', 'Gigabytes per minute', 'n')}${th('<span class="u">GB/h</span>', 'Gigabytes per hour', 'n')}${th('<span class="u">GB/day</span>', 'Gigabytes per shooting day', 'n')}${th('Per card', 'Recording time on one ' + j.card_gb + ' GB card', 'n')}${th('Cards/day', 'Cards used in one shooting day', 'n')}${th('Basis')}</tr>${rows}</table></div>
      ${j.unverified_rows ? `<p class="muted small note-est">${j.unverified_rows} row${j.unverified_rows === 1 ? '' : 's'} marked <span class="est">est.</span> ${j.unverified_rows === 1 ? 'is' : 'are'} scaled from a nearby format, not the maker's own number.</p>` : ''}`;
  }
  async function viewCalc() {
    const d = remembered();
    $('#main').innerHTML = `<div class="pgh"><h1 style="margin:0;font-size:var(--t4)">Calculator</h1><span class="muted small">Works offline: all figures are built in.<span id="c-lib" hidden></span></span></div>
      <div class="calc"><div class="in"><div id="c-cams"></div><button class="btn" id="c-add">Add camera</button>
        <h2 class="sec">The shoot</h2><div class="panel"><div class="g" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px">
        <label class="f">Hours per day<input id="c-hours" type="number" step="0.25" inputmode="decimal" value="${d.hours}"></label><label class="f">Shoot days<input id="c-days" type="number" inputmode="numeric" value="${d.days}"></label>
        <label class="f">Card size (GB)<input id="c-card" type="number" inputmode="numeric" value="${d.card}"></label><label class="f">Copies<input id="c-copies" type="number" inputmode="numeric" value="${d.copies}"></label>
        <label class="f">Drive speed (MB/s)<input id="c-mbs" type="number" inputmode="numeric" value="${d.mbs}"></label></div></div></div>
        <div class="out"><div class="panel" id="c-out" aria-live="polite"><span class="skel"></span></div></div>
        <div class="tbl"><div class="panel" id="c-tbl"></div></div></div>`;
    const c = await (await fetch('/api/calc/cameras')).json(); cams = c.cameras; lib = c.library; n = 0;
    $('#c-lib').textContent = lib; $('#c-lib').parentElement.title = 'Figure sets: ' + lib;
    const add = () => { $('#c-cams').insertAdjacentHTML('beforeend', camHtml(n++)); wire($('#c-cams').lastElementChild); };
    add(); $('#c-add').onclick = add;
    ['hours', 'days', 'card', 'copies', 'mbs'].forEach((k) => ($('#c-' + k).oninput = calc));
    $('#c-cams').addEventListener('click', (e) => { const b = e.target.closest('[data-c-rm]'); if (b) { b.closest('.cam').remove(); calc(); } });
  }
  if (typeof VIEWS !== 'undefined') VIEWS.calc = viewCalc;
})();
