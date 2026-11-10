"""First end-to-end pass of the engine with the stub worker: one clip, every stage, rows, tags, scratch cleanup, lock files."""
import json
import os

from locate_fix import lw, drive, add_clip       # noqa: F401
from dit import locate, locate_store as S, locate_lock as LL


def test_one_clip_runs_all_stages(lw):
    jid, rel = lw.add_clip(dur=6.0)
    e = lw.engine()
    assert e.queue_scan() == 1
    out = drive(e, 600)
    assert out[-1] == "idle", out[-5:]
    runs = S.runs_of(jid, rel)
    assert len(runs) == 1
    r = runs[0]
    assert r["frames_total"] == 6 and r["n_all"] == 6
    st = S.stats(r)
    assert st["complete"] and st["pct"] == 100.0 and not st["failed"]
    rows = S.unit_rows(r["run_id"])
    kinds = {x["kind"] for x in rows}
    assert "analyzed" in kinds
    tags = S.tags_of(jid, rel)
    assert tags and tags[0]["frames"] >= 1
    # the want file is released and the worker is gone after idle unload
    e.clock.t += 400
    e.step()
    assert e.worker is None
    assert json.load(open(LL.want_path()))["state"] == "released"
    assert not [f for f in os.listdir(os.path.join(os.environ["LOCATE_MODEL_LOCK"] and os.path.dirname(os.environ["LOCATE_MODEL_LOCK"]), "data", "locate-scratch")) if f.startswith("dit-frame-")]
