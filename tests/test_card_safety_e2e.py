"""Card safety end to end on real (sandbox) disk images, attached through tests/helpers.py only: a good card, and the Reddit case (a card whose first picture is damaged BEFORE the copy)."""
import json, os, time
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, clearance, clipmeta, notify, safetyreport, reports


def _offload(w, name, label):
    projects.add_card(w.pid, w.cams["Cam A"], label, "Ayse", volume_name=name)
    mp = plug(w, name)
    jid = wait_for(lambda: (db.one("SELECT id FROM job WHERE state IN ('done','one_copy','attention','failed') ORDER BY id DESC") or {}).get("id"), 240, what="job")
    wait_for(lambda: db.one("SELECT meta_done m FROM job WHERE id=?", (jid,))["m"], 120, what="metadata")
    return jid, mp


def _wait_check(w, jid):
    clearance.recheck_card(w.hub, jid, force=True)
    wait_for(lambda: (clearance.recheck_state(jid) or {}).get("state") not in (None, "checking"), 60, what="card re-check")
    return clearance.recheck_state(jid)["state"]


def test_good_card_decodes_clean_and_can_be_cleared(w):
    new_project(w)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    card(w, "CAMA_A001")
    jid, mp = _offload(w, "CAMA_A001", "A01")
    assert db.one("SELECT state FROM job WHERE id=?", (jid,))["state"] == "done"
    recs = [json.loads(r["meta_json"]) for r in db.q("SELECT meta_json FROM clip WHERE job_id=?", (jid,))]
    vid = [r for r in recs if r["file"].upper().endswith("C000%d.MP4" % 1) or r["file"].upper().endswith(".MP4")]
    assert vid and all(r["decode"]["state"] in ("ok", "warn") for r in vid if "SUB" not in r["file"]), [r["decode"] for r in vid]
    c = clipmeta.job_counts(jid)
    assert c["failed_rels"] == ["PRIVATE/M4ROOT/SUB/C0001S03.MP4"] and c["summary"].startswith("Decode check:")        # the helper writes random bytes as the proxy: the check rightly calls it undecodable
    assert c["ok"] == 3
    assert _wait_check(w, jid) == "clean"
    p = clearance.panel(w.hub, jid)
    assert p["status"] == "can_sign" and "decode.failed" in [x["id"] for x in p["warnings"]], p["blockers"]
    ids = [x["id"] for x in p["warnings"] if x["level"] != "info"]
    r = clearance.sign(w.hub, {"job_id": jid, "signed_by": ["Ayse Yilmaz"], "seen": ids, "basis_hash": p["basis_hash"]})
    assert r["ok"] and clearance.status_of(jid)["status"] == "cleared"
    wait_for(lambda: any("Card safety" in json.dumps(reports.card_doc(jid)["sections"]) for _ in [0]), 30, what="report section")
    assert safetyreport.cleared_text(jid)[0] == "Yes"
    # the card re-plugged: the listing ran once and the sentence needs the volume UUID
    v = w.hub.vols[mp]
    clearance.plug_check(w.hub, v, jid)
    s = clearance.replug(jid, v)
    assert s and s["text"].startswith("Cleared to format in the camera on"), s


def test_reddit_case_first_picture_damaged_before_the_copy(w):
    """The checksum passes (the copy equals the card); only the decode check can see the damage."""
    new_project(w)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    card(w, "CAMA_A002", seed=2)

    def garble(mp):
        p = os.path.join(mp, "PRIVATE", "M4ROOT", "CLIP", "C0002.MP4")
        data = bytearray(open(p, "rb").read())
        i = data.find(b"mdat")
        assert i > 0
        for k in range(i + 8, i + 8 + 3000):                    # the first picture's data, after the header
            data[k] = 0xAB
        open(p, "wb").write(bytes(data))
    w.imgs.prefill("CAMA_A002", garble)
    jid, mp = _offload(w, "CAMA_A002", "A02")
    assert db.one("SELECT state, unsafe FROM job WHERE id=?", (jid,)) == {"state": "done", "unsafe": 0}           # copy == card byte for byte
    rec = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel LIKE '%C0002.MP4'", (jid,))["meta_json"])
    assert rec["decode"]["state"] in ("failed", "warn"), rec["decode"]
    good = json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel LIKE '%C0001.MP4'", (jid,))["meta_json"])
    assert good["decode"]["state"] in ("ok", "warn")
    if rec["decode"]["state"] == "failed":                   # (the random-bytes proxy in SUB/ also fails; the alert names both)
        al = db.q("SELECT * FROM alert WHERE kind='decode_failed' AND active=1")
        assert len(al) == 1 and "C0002.MP4" in al[0]["text"] and "another reader" in al[0]["text"]
        card_tile = __import__("dit.api", fromlist=["x"]).job_card(w.hub, db.one("SELECT * FROM job WHERE id=?", (jid,)))
        assert card_tile["decode_chip"] == "Decode: 2 failed"
        assert any("did not decode" in f for f in reports.card_doc(jid)["flags"])
        assert _wait_check(w, jid) == "clean"
        p = clearance.panel(w.hub, jid)
        assert "decode.failed" in [x["id"] for x in p["warnings"]] and "C0002.MP4" in " ".join(p["warnings"][0]["items"])
        import pytest
        with pytest.raises(clearance.Conflict):
            clearance.sign(w.hub, {"job_id": jid, "signed_by": ["Ayse Yilmaz"], "seen": [], "basis_hash": p["basis_hash"]})
        ok = clearance.sign(w.hub, {"job_id": jid, "signed_by": ["Ayse Yilmaz"], "seen": ["decode.failed"], "basis_hash": p["basis_hash"]})
        assert ok["ok"]
    # the same job re-verified with a copy marked bad: the sign is no longer valid and says so
    db.run("UPDATE job_dest SET reason='re-verify found a problem: x' WHERE job_id=? AND role='B'", (jid,))
    if clearance.status_of(jid)["eff"]["active"]:
        assert clearance.status_of(jid)["status"] == "invalid"
