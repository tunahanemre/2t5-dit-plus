'use strict';
/* LANES WIRE: the ONE place that knows the service dialect (docs/SYNCPLUS-API.md of feature/syncplus, v1 draft b5a5db4) and turns it into the model ui/lanes.js draws, and lanes.js's own operations into service calls.
   DITWire.sp(api, sessionId)  -> backend for DITLanes.create (SYNC+: /api/sp/*, Undo/Redo on the server)
   DITWire.dit(api, projectId, dayId) -> backend for the DIT+ Sync tab (/api/sync/*, /api/mc/*, /api/names; the answer carries inverse / redo ops that the page keeps for this window session)
   Model out (what lanes.js reads): { session:{id}, media_mode, multicam, dailies_count, time_base, extent, tracks:[{id,kind,name,pos,label,added}], clips:[{key,name,kind,track,t,t_own,dur,state,reason,hand,bound,group,pair,no_dailies,
   other_mac,link,channels,tc,not_confirmed,scratch_only,changed}], groups, undo, warnings }.
   Operations in (lanes.js): add, remove|hide, assign, bind, unbind, release, sort, rename, media, multicam, group, split, group-rename, group-release, nudge, channel, dailies.
   Never sends a path. Clip keys are "<job_id>|<rel>". Wherever the draft is silent (names refs for roll / recorder scope, the DIT+ media-mode route) this file says so in a comment and takes the simplest documented route. */
const DITWire = (() => {
  const split = (key) => { const i = String(key).indexOf('|'); return { job_id: +String(key).slice(0, i), rel: String(key).slice(i + 1) }; };
  const STATE = { matched: 'matched', locked: 'locked', check_drift: 'drift', candidates: 'candidates', not_synced: 'notsynced', matching: 'pending', no_match: 'nomatch' };
  const jref = (o) => '{' + Object.keys(o).sort().map((k) => JSON.stringify(k) + ':' + JSON.stringify(o[k])).join(',') + '}';              /* names.jref: sorted keys, no spaces */
  const camRef = (label) => jref({ label: String(label || '').replace(/\s+/g, ' ').trim().toLowerCase() });
  const fileRef = (key) => { const k = split(key); return jref({ job: k.job_id, rel: k.rel }); };

  const reorderOpts = (so) => { const r = so && so.sync_reorders; return r && typeof r === 'object' ? { video: { reorder: r.video !== false }, sound: { reorder: r.sound !== false } } : null; };      // sync_options.sync_reorders {video, sound} -> the lanes' options
  function model(raw) {
    const tracks = [], clips = new Map(), ids = new Set();
    ['video', 'sound'].forEach((k) => ((raw.tracks && raw.tracks[k]) || []).forEach((t, i) => { ids.add(t.id); tracks.push({ id: t.id, kind: k, name: t.name || t.label || t.id, pos: t.pos != null ? t.pos : i, label: t.label, added: !!t.added }); }));
    const trackFor = (v) => { if (v == null) return null; if (ids.has(v)) return v; const t = tracks.find((x) => x.name === v || x.label === v); return t ? t.id : v; };
    const map = (b, tid) => {
      const l = (b.links && b.links[0]) || null;
      return { key: b.key, name: b.name || b.key, kind: b.kind, track: tid, t: b.start_s != null ? b.start_s : null, t_own: b.start_s != null ? b.start_s : null, dur: b.dur_s || 0,
        state: b.offline ? 'offline' : (STATE[b.state] || 'notsynced'), reason: b.reason || null, hand: !!b.placed_by_hand, bound: trackFor(b.bound_to), group: b.group || null, pair: l ? l.pair : null,
        no_dailies: !b.dailies, other_mac: !!b.other_mac, link: l ? { name: l.name, method: l.method, offset_frames: l.offset_frames, key: l.key } : null, channels: b.channels || [], tc: b.tc || null,
        not_confirmed: !!b.not_confirmed, scratch_only: !!b.scratch_only, changed: !!b.changed, name_refs: b.name_refs || null, thumb: b.thumb || null, film: b.film || null, peaks: b.peaks || null, fps: b.fps || null,
        unsynced: !!b.unsynced, attempted: b.attempted !== false, sync_t: b.sync_start_s != null ? b.sync_start_s : null,
        prev_track: b.prev_track != null ? trackFor(b.prev_track) : null, prev_t: b.prev_start_s != null ? b.prev_start_s : (b.prev_t != null ? b.prev_t : null) };      // where the clip was before the last sync, if the service says (the slide starts there when the old payload does not have the clip)
    };
    ['video', 'sound'].forEach((k) => ((raw.tracks && raw.tracks[k]) || []).forEach((t) => (t.clips || []).forEach((b) => { if (b && b.key) clips.set(b.key, map(b, t.id)); })));
    (raw.no_track || []).forEach((b) => { if (b && b.key) clips.set(b.key, map(b, null)); });
    (raw.no_match || []).forEach((b) => { if (b && b.key) { const c = map(b, b.track || null); c.state = 'nomatch'; clips.set(b.key, c); } });
    const list = [...clips.values()], dl = list.filter((c) => !c.no_dailies).length;
    const avail = raw.media && raw.media.dailies_available != null ? !!raw.media.dailies_available : dl > 0;
    return { session: { id: raw.session }, media_mode: raw.media_mode || (raw.media && raw.media.mode) || 'raw', multicam: raw.multicam || 'auto', dailies_count: avail ? Math.max(dl, 1) : 0, time_base: 0, extent: raw.extent || null,
      tracks, clips: list, groups: raw.groups || [], options: reorderOpts(raw.sync_options), sync_seq: raw.sync_seq != null ? raw.sync_seq : null, warnings: raw.warnings || [], names_version: raw.names_version, counts: raw.counts || null, status: raw.status || '', undo: { can_undo: false, can_redo: false, label: '' } };
  }

  /* shared operation translation. ctx: {mode, api, scope:{session}|{project_id, day_id}, last: ()=>model} */
  function make(ctx) {
    const sp = ctx.mode === 'sp', S = () => ctx.scope(), P = (p) => (sp ? '/' + p : '/' + p);
    const post = (path, body) => ctx.api(path, Object.assign({}, S(), body));
    const track = (body) => post(sp ? '/track' : '/sync/track', body);
    const keys = (a) => a.map(split);
    const L = () => ctx.last() || { tracks: [], clips: [], groups: [] };
    async function op(b) {
      const m = L();
      switch (b.op) {
        case 'add': return track(Object.assign({ action: 'add', kind: b.kind }, b.name ? { name: b.name } : {}, b.after ? { after_track: b.after } : {}, b.takeDefault ? { take_default: true, except_clips: keys(b.takeDefault) } : {}));          // name + after_track: a track named after a dropped folder, directly under the hovered track
        case 'remove': case 'hide': return track({ action: 'remove', track: b.track });
        case 'assign': return track(Object.assign({ action: 'assign', clips: keys(b.clips), track: b.track }, b.soft ? { _soft: true } : {}));          // _soft: a FOLDER add / drop binds the track to its device and is NOT a hand placement (no lock, no "Placed by hand"); a single-clip drag stays a hand placement
        case 'sync': return track({ action: 'sync' });                                          // the Sync button: -> {ok, sync_seq, moves[], counts, unsynced, message}
        case 'sync-option': return track({ action: 'sync_option', option: 'sync_reorders', kind: b.kind, value: !!b.value });     // per kind, stored by the service (an Undo step in SYNC+): -> {sync_options}
        case 'bind': return track(Object.assign({ action: 'assign', clips: keys(b.clips), track: b.track, whole_drop_sound: true }, b.soft ? { _soft: true } : {}));
        case 'unbind': return track({ action: 'unbind', clips: keys(b.clips) });
        case 'release': return track({ action: 'release', clips: keys(b.clips) });
        case 'sort': return track({ action: 'sort' });
        case 'rename': return track({ action: 'rename', track: b.track, name: b.name });                // the track route writes the right names row (angle / recorder_label) and the Undo ops
        case 'channel': {
          const c = m.clips.find((x) => x.key === b.clip), sc = b.scope || 'file', ref = ((c && c.name_refs) || {})[sc] || (sc === 'file' ? fileRef(b.clip) : null);          // the server's name_refs (docs 1.5): file, roll, recorder
          if (!ref) return { error: 'This recorder has no serial number, so its channels cannot be renamed for the whole recorder.' };
          const body = { scope: sc, ref, ch: +b.ch };
          if (b.name !== undefined) body.name = b.name; if (b.on !== undefined) body.on = b.on;
          return post('/names', body);
        }
        case 'media': return sp ? ctx.api('/media-mode', Object.assign({}, S(), { mode: b.value })) : ctx.api('/settings', { media_mode: b.value });        // DIT+ route: not in the draft; the settings call ignores a key it does not know
        case 'multicam': return sp ? ctx.api('/settings', Object.assign({}, S(), { multicam: b.value })) : ctx.api('/settings', { sync_multicam: b.value === 'auto' });        // DIT+: a bool, persisted server side
        case 'group-rename': return post('/mc/rename', { gid: b.group, name: b.name });
        case 'group-release': return post('/mc/release', { gid: b.group });
        case 'split': { const c = m.clips.find((x) => x.key === b.clip); if (!c || !c.group) return { error: 'That clip is not in a group.' }; const k = split(c.key); return post('/mc/split', { gid: c.group, vjob: k.job_id, vrel: k.rel }); }
        case 'group': return post('/mc/regroup', { members: b.clips.map((k) => { const s = split(k); return { vjob: s.job_id, vrel: s.rel }; }) });
        case 'nudge': { const c = m.clips.find((x) => x.key === b.clip); if (!c || !c.link || !c.link.key) return { error: 'This clip has no linked sound to move.' }; const v = split(c.key), a = split(c.link.key);
          return post('/sync/nudge', { vjob: v.job_id, vrel: v.rel, ajob: a.job_id, arel: a.rel, delta_frames: b.frames }); }
        case 'dailies': if (!sp) return { error: 'Dailies are matched in SYNC+.' }; return post('/dailies/treat', { clip: split(b.clip), as: b.as === 'dailies' ? 'dailies_of' : 'picture', of: b.of ? split(b.of) : undefined });
        default: return { error: 'Unknown operation ' + b.op };
      }
    }
    return { op, post, track };
  }

  function sp(api, sid) {
    let last = null; const w = make({ mode: 'sp', api, scope: () => ({ session: sid() }), last: () => last });
    return {
      load: async () => { const [l, u] = await Promise.all([api('/lanes?session=' + encodeURIComponent(sid())), api('/undo?session=' + encodeURIComponent(sid())).catch(() => null)]);
        last = model(l); if (u) last.undo = { can_undo: !!u.can_undo, can_redo: !!u.can_redo, label: u.undo_label || '' }; return last; },
      op: w.op, undo: (dir) => api('/undo', { session: sid(), redo: dir === 'redo' }), post: w.post, model: () => last
    };
  }
  function dit(api, pid, day) {
    let last = null; const w = make({ mode: 'dit', api, scope: () => ({ project_id: pid(), day_id: day ? day() : undefined }), last: () => last });
    return {
      load: async () => { last = model(await api('/sync/lanes?project_id=' + encodeURIComponent(pid()) + (day && day() ? '&day_id=' + encodeURIComponent(day()) : ''))); return last; },
      op: w.op, replay: (ops) => api('/sync/ops', { project_id: pid(), ops }), post: w.post, model: () => last
    };
  }
  return { model, sp, dit, split, jref, camRef, fileRef };
})();
