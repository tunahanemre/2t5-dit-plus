'use strict';
/* The occasional "visit our website or support the work" message: a CENTERED in-page dialog (KIT.dialog, the app's own dialog family: dim scrim, focus trap, Esc, focus returns).
   Never a native dialog. The links come from brand.js (DITBrand.site / DITBrand.donate): one place. Donate shows only once the setting sponsors_live is true (GitHub Sponsors open);
   until then only the website button shows.
   When (all of it is remembered per Mac in the settings nudge_on and nudge_state, which the other Mac never receives):
     - at most once every EVERY_DAYS days,
     - the first time only after the app was used on FIRST_AFTER_DAYS_USED different days,
     - "Not now" (or Esc, or a click outside) = SNOOZE_DAYS days of quiet.
   Never while: an offload, copy, verify, proxy, dailies or format runs, the player / a drawer / a dialog / a menu is open, first run, the window is not focused, this page is read-only
   (the phone), or someone is typing. If it would show then, it waits: the check runs again every CHECK_MS, so it comes at the next quiet moment.
   Any other screen can say "I am busy" with the attribute data-dit-busy on any element (the format screen uses it) or the class dit-busy on <html>.
   Classic script: uses S, KIT (app.js, kit.js). */
(() => {
  const CFG = {
    EVERY_DAYS: 14,                 // the one interval: at most one showing per this many days
    FIRST_AFTER_DAYS_USED: 3,       // the app must have been used on this many different days before the first showing
    SNOOZE_DAYS: 30,                // "Not now"
    KEEP_DAYS: 8,                   // days of use remembered (only the count up to FIRST_AFTER_DAYS_USED matters)
    CHECK_MS: 15000, INPUT_QUIET_MS: 3000,
  };
  const DAY = 86400000;
  const TEXT = { title: '2T5 DIT+', headline: 'Made by 2T5', body: '2T5 DIT+ is free for you. If it helps your shoots, visit our website or support the work.', visit: 'Visit 2t5.co', donate: 'Donate', no: 'Not now' };
  const BUSY_JOB = /^(running|queued|paused|waiting|starting|identifying|copying|verifying|encoding|formatting)/;
  const BUSY_CARD = /^(running|queued|paused|waiting|waiting_copy|blocked|attention|one_copy|mhl_error|identifying|starting|copying|verifying|formatting)$/;
  const LAYERS = '.dlg-bg, .drw, [role="dialog"], [role="menu"], #thememenu, .top [aria-expanded="true"]';
  let ST = null;                   // nudge_state: {days:[YYYY-MM-DD], shown: ms, snooze: ms}
  let lastInput = 0, open = null, checking = false;
  const dayKey = (t) => { const d = new Date(t); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
  const cfg = () => (S.st && S.st.settings) || {};
  const sup = () => 'nudge_on' in cfg();
  const state = () => {
    if (!ST) { const s = cfg().nudge_state; ST = { days: Array.isArray(s && s.days) ? s.days.slice() : [], shown: +(s && s.shown) || 0, snooze: +(s && s.snooze) || 0 }; }
    return ST;
  };
  async function save(patch) {
    const prev = ST; ST = { ...state(), ...patch };
    try { const r = await fetch('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nudge_state: ST }) }); if (!r.ok) throw new Error(String(r.status)); return true; }
    catch (e) { ST = prev; return false; }
  }
  const isTyping = () => { const a = document.activeElement; return !!a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable); };
  ['pointerdown', 'keydown'].forEach((t) => document.addEventListener(t, () => { lastInput = Date.now(); }, true));

  /* the synchronous part: why it must not show now (null = nothing in the way); order matters only for the message */
  function reason() {
    if (open) return 'open';
    if (!S.st) return 'loading';
    if (S.ro) return 'read-only';
    if (!sup()) return 'unsupported';
    if (cfg().nudge_on === false) return 'off';
    if (S.down) return 'offline';
    if (document.hidden || !document.hasFocus()) return 'unfocused';
    if (S.view === 'ready' || (window.DITReady && DITReady.shouldOpen())) return 'first-run';
    if (document.documentElement.classList.contains('pl-open') || document.querySelector('.plyr')) return 'player';
    if ([...document.querySelectorAll(LAYERS)].some((e) => !e.closest('[hidden]') && e.getClientRects().length)) return 'layer';     // a drawer, dialog, menu, popover or the alerts panel that is really on screen
    if (document.documentElement.classList.contains('dit-busy') || document.querySelector('[data-dit-busy]')) return 'busy-format';
    const st = S.st, bad = (st.cards || []).concat(st.recent_jobs || []).some((c) => BUSY_CARD.test(String(c.state || '')));
    if (bad) return 'busy-offload';
    if (isTyping()) return 'typing';
    if (Date.now() - lastInput < CFG.INPUT_QUIET_MS) return 'input';
    return null;
  }
  /* the timing rules, on the clock (Date.now): null = due */
  function due(now) {
    const s = state();
    if (s.days.length < CFG.FIRST_AFTER_DAYS_USED) return 'few-days';
    if (now < s.snooze) return 'snoozed';
    if (s.shown && now - s.shown < CFG.EVERY_DAYS * DAY) return 'too-soon';
    return null;
  }
  async function queueBusy() {
    try {
      const r = await fetch('/api/queue?clips=0&all=1', { cache: 'no-store' }); if (!r.ok) return false;
      const j = await r.json();
      return !!j.offload_running || (j.jobs || []).some((x) => BUSY_JOB.test(String(x.state || '')));
    } catch (e) { return false; }                // the route is not there: nothing runs in it
  }
  /* one more day of use, remembered (only counted while the window is really in use) */
  async function markDay() {
    if (!S.st || S.ro || !sup() || document.hidden || !document.hasFocus()) return;
    const k = dayKey(Date.now()), s = state();
    if (s.days.includes(k)) return;
    await save({ days: s.days.concat(k).slice(-CFG.KEEP_DAYS) });
  }
  function show() {
    const brand = window.DITBrand || {}, site = brand.site || 'https://2t5.co', donate = brand.donate || '';
    const withDonate = !!donate && cfg().sponsors_live === true;
    const link = (cls, href, label, key) => `<a class="btn ${cls}" href="${href}" target="_blank" rel="noopener noreferrer" data-brand-link data-nd="${key}">${label}</a>`;
    let choice = null;
    const d = KIT.dialog({
      title: TEXT.headline,                    // KIT's own header is hidden by nudge.css: the big centered headline below is the dialog's name
      html: `<div class="nd-logo"><span class="mk" role="img" aria-label="2T5 Film logo" data-nd-logo></span><span class="nd-name">${TEXT.title}</span></div><h2 class="nd-h" id="nd-head">${TEXT.headline}</h2><p class="nd-p" id="nd-desc">${TEXT.body}</p><div class="nd-foot">${link('pri', site, TEXT.visit, 'visit')}${withDonate ? link('', donate, TEXT.donate, 'donate') : ''}<button type="button" class="btn ghost" data-nd="no">${TEXT.no}</button></div>`,
      onclose: () => { open = null; if (!choice) snooze(); },
    });
    open = d; d.el.classList.add('nd'); d.el.parentElement.classList.add('nd'); d.el.setAttribute('aria-labelledby', 'nd-head'); d.el.setAttribute('aria-describedby', 'nd-desc');
    const no = d.el.querySelector('[data-nd="no"]');
    no.addEventListener('click', () => d.close());
    d.el.querySelectorAll('a[data-nd]').forEach((a) => a.addEventListener('click', () => { choice = a.dataset.nd; setTimeout(() => d.close(), 0); }));
    no.focus();                      // the safe button takes focus; Esc, the X and a click outside all mean "Not now" too
    return d;
  }
  function snooze() { save({ snooze: Date.now() + CFG.SNOOZE_DAYS * DAY }); }
  async function check() {
    if (checking) return 'checking';
    checking = true;
    try {
      await markDay();
      let why = reason() || (sup() && S.st && !S.ro ? due(Date.now()) : null);
      if (why) return why;
      if (await queueBusy()) return 'busy-queue';
      why = reason(); if (why) return why;                       // things may have changed during the probe
      if (!(await save({ shown: Date.now() }))) return 'save-failed';     // remembered BEFORE it shows: a crash never makes it come twice
      show(); return 'shown';
    } finally { checking = false; }
  }
  if (!window.__ditNudgeManual) {          // tests set this flag to call check() themselves; the page never does
    setTimeout(check, 6000);
    setInterval(check, CFG.CHECK_MS);
    window.addEventListener('focus', () => setTimeout(check, 1200));
  }
  window.DITNudge = { CFG, TEXT, check, reason, due: () => due(Date.now()), state: () => ({ ...state(), days: state().days.slice() }), isOpen: () => !!open };
})();
