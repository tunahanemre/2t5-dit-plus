"""SYNC+ clip colors: a clip no Sync run has tried is "attempted: false" (the page paints it neutral grey, not red); the Sync button marks every clip of the session as tried
(kept in the database, so it survives a reload); DIT+ (roster) always reports attempted. Sandbox media only."""
import avsynth as S  # noqa: F401
from sp_rig import sp, add, make_set  # noqa: F401
from dit import synclanes, avsync, db


def all_blocks(m):
    out = []
    for k in synclanes.KINDS:
        for tr in m["tracks"][k]:
            out += tr["clips"]
    out += m.get("no_track", []) + m.get("no_match", [])
    return out


def test_attempted_is_false_until_a_sync_run_has_processed_the_clip(sp):
    make_set(sp)
    add(sp, sp.media)                                                    # files are in the session, no Sync run yet
    blocks = all_blocks(synclanes.model(sp.session))
    assert blocks and all(b["attempted"] is False for b in blocks)
    assert synclanes.attempted_keys(sp.session) == set()

    out = synclanes.sync_now(sp.session, "sp")
    assert out["ok"]
    blocks = all_blocks(synclanes.model(sp.session))
    assert blocks and all(b["attempted"] is True for b in blocks)        # tried: an unsynced one is now red, a synced one green

    keys = synclanes.attempted_keys(sp.session)                          # read fresh from the database: it is kept, not remembered by the page
    assert keys == {(c["job_id"], c["rel"]) for c in avsync.load_clips(sp.session)}
    assert db.one("SELECT COUNT(*) n FROM sp_attempt WHERE project_id=?", (sp.session,))["n"] == len(keys)


def test_dit_plus_roster_always_reports_attempted(sp):
    make_set(sp)
    add(sp, sp.media)
    blocks = all_blocks(synclanes.model(sp.session, roster=True))
    assert blocks and all(b["attempted"] is True for b in blocks)        # DIT+ colors are unchanged
