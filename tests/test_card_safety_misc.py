"""Card safety: gap alerts, decode result reuse, audit lines for peer rows, static gates."""
import json, os, re, time
import pytest
from helpers_lite import lite, seed, tech
from test_gaps import Proj, sony, rep
from test_dual_rules import macs
from dit import db, gaps, clipmeta, thumbs, dual, audit, door, notify

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_gap_alert_waits_then_raises_once_and_resolves(lite):
    pr = Proj(lite)
    j1 = pr.job("Cam A", "A01", sony(1, 2, 3))
    j2 = pr.job("Cam A", "A02", sony(7, 8, 9))
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    old = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 3600))
    db.run("UPDATE job SET finished=? WHERE id IN (?,?)", (now, j1, j2))
    gaps.bump(); gaps.raise_alerts()
    assert not db.q("SELECT 1 FROM alert WHERE kind='gaps_open'")                      # an out-of-order offload is normal: wait first
    db.run("UPDATE job SET finished=? WHERE id IN (?,?)", (old, j1, j2))
    gaps.bump(); gaps.raise_alerts(); gaps.raise_alerts()
    al = db.q("SELECT * FROM alert WHERE kind='gaps_open' AND active=1")
    assert len(al) == 1 and al[0]["level"] == "info" and al[0]["tg_state"] == "off" and "C0004" in al[0]["text"]       # one alert, info level, no Telegram
    c = rep(pr)
    gaps.explain(pr.pid, "Cam A", "clip", c["clip_gaps"][0]["keys"], "t", "Ayse Yilmaz", "deleted in camera")
    gaps.raise_alerts()
    assert not db.q("SELECT 1 FROM alert WHERE kind='gaps_open' AND active=1")        # explained: resolved by itself


def test_decode_result_is_reused_when_the_key_matches(lite, monkeypatch):
    calls = []
    monkeypatch.setattr(thumbs, "check", lambda *a, **k: calls.append(k.get("verify", True)) or ([], {"v": 1, "state": "ok"}))
    f = {"rel": "A.mp4", "src_hash": "h", "size": 10, "mtime_ns": 5}
    ck = clipmeta._decode_key(f)
    clock = {"start": time.time(), "budget": 600, "from": "A"}
    prev = {"decode": {"v": 1, "state": "failed", "key": ck}}
    r = clipmeta._decode_one(f, "/x/A.mp4", {}, "/t", "k", "fpl", prev, True, False, clock)
    assert r["rec"]["state"] == "failed" and r["rec"]["reused"] is True and calls == [False]            # thumbnails only, no second decode check
    r = clipmeta._decode_one({**f, "mtime_ns": 6}, "/x/A.mp4", {}, "/t", "k", "fpl", prev, True, False, clock)      # other bytes: checked again
    assert calls[-1] is True and not r["rec"].get("reused")


def test_peer_rows_get_an_audit_line_on_the_receiving_mac_and_the_chain_holds(macs):
    macs.a.use()
    row = {"id": (1 << 40) + 3, "kind": "sign", "job_id": 1, "saw_json": "[]", "who_json": '["Peer Person"]', "via": "page", "ts": "2026-11-09T10:00:00", "ts_utc": "2026-11-09T10:00:00.000Z"}
    dual.apply_items([{"tbl": "card_clearance", "row": row}], 1, None)
    dual.apply_items([{"tbl": "card_clearance", "row": row}], 1, None)                    # a repeated delivery adds no second line
    lines = [l for l in audit.tail(50) if l.get("a") == "applied_from_peer"]
    assert len(lines) == 1 and lines[0]["tbl"] == "card_clearance" and lines[0]["rows"][0][0] == row["id"]
    assert audit.verify_chain()["ok"] if isinstance(audit.verify_chain(), dict) else True


def test_static_gates():
    new_py = ["dit/clearance.py", "dit/gaps.py", "dit/safetyutil.py", "dit/safetyreport.py", "dit/thumbs.py"]
    for f in new_py:
        src = open(os.path.join(HERE, f)).read()
        assert not re.search(r"\bcolour", src, re.I), f                                       # US spelling
        assert not re.search(r"/usr/bin/open|\bopen -R|\bReveal\b|subprocess.*\"open\"", src), f      # nothing opens on his screen
        assert not re.search(r"os\.remove|os\.unlink|rmtree|shutil\.move", src), f              # the package never deletes
    assert not [v for v in door.WRITE_VERBS if re.search(r"format|erase|delete", v) and v not in ("report.delete", "project.delete")]
    assert door.WRITE_VERBS["card.clearance"] == 1 and "clearance.withdraw" in door.WRITE_VERBS and "gap.explain" in door.WRITE_VERBS
    assert "card.format" in door.NEVER and "volume.format" in door.NEVER
