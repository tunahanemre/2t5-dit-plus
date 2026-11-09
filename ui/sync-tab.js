'use strict';
/* DIT+ SYNC TAB, the lanes page (spec 9): the project's clips on camera and sound tracks (ui/lanes.js, the same component SYNC+ uses) with the clip browser rail on its left (ui/clipbrowse.js).
   Replaces the Sync tab's "Lanes" page (ui/sound.js viewLanes) ONLY when the server has the new route GET /api/sync/lanes (docs/SYNCPLUS-API.md section 2); a server without it keeps the older page untouched.
   Differences from SYNC+: the camera tracks are the project's roster, Remove track only HIDES a lane ("Hid track B cam. Its 4 clips now have no track."), Undo covers this window session, there is no Add files / Export here.
   Uses $, S, api, VIEWS, TABOF (app.js), DITLanes, DITWire, DITClipBrowse. No native dialog. */
(() => {
  if (typeof VIEWS === 'undefined') return;
  const old = VIEWS.lanes, enc = encodeURIComponent;
  let cur = null;
  const teardown = () => { if (cur) { try { cur.lanes.destroy(); cur.cb.destroy(); } catch (e) { /* the page is gone */ } cur = null; } };
  const pid = () => (S.st && S.st.project && S.st.project.id) || 0;
  const day = () => (S.st && S.st.day && S.st.day.id) || null;

  async function viewLanes() {
    teardown();
    if (!pid()) { if (old) return old(); return; }
    try { await api('/sync/lanes?project_id=' + enc(pid()) + (day() ? '&day_id=' + enc(day()) : '')); }
    catch (e) { if (old) return old(); throw e; }                                 /* an older server: the previous page */
    const m = document.getElementById('main'); m.textContent = '';
    const wrap = document.createElement('div'); wrap.className = 'st-wrap'; wrap.setAttribute('data-sync-tab', '');
    const cbh = document.createElement('div'); cbh.id = 'st-cb'; const lnh = document.createElement('div'); lnh.id = 'st-ln'; wrap.append(cbh, lnh); m.append(wrap);
    const wire = DITWire.dit(api, pid, day);
    let cb = null;
    const lanes = DITLanes.create(lnh, {
      mode: 'dit', poll: 4000, backend: { load: () => wire.load(), op: (b) => wire.op(b), replay: (ops) => wire.replay(ops) },
      thumb: (c) => { const i = c.key.indexOf('|'); return '/api/thumb/' + c.key.slice(0, i) + '/' + enc(c.key.slice(i + 1)); },
      onData: () => { if (cb) cb.refresh(); },
      onError: (e) => lanes && lanes.say(e.message || 'Could not read the lanes.', 'bad')
    });
    cb = DITClipBrowse.create(cbh, {
      api, projectId: pid, open: matchMedia('(max-width:900px)').matches ? false : undefined,
      trackName: (id) => { const t = lanes.state().d && lanes.state().d.tracks.find((x) => x.id === id); return t ? t.name : ''; },
      tracks: () => (lanes.state().d ? lanes.state().d.tracks : []),
      onPlace: (items, trackId) => lanes.dropClips(items, trackId, false)
    });
    cur = { lanes, cb };
    window.DITSyncTab = { lanes, cb, wire };
  }
  VIEWS.lanes = viewLanes;
  if (typeof TABOF !== 'undefined') TABOF.lanes = 'sync';
  document.addEventListener('dit-view', (e) => { if (e.detail && e.detail.view !== 'lanes') teardown(); });
})();
