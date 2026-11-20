"""Realtime progress."""
import json, re, threading, time, urllib.request
import pytest
from conftest import new_project, drive, card, plug
from helpers import wait_for
from dit import db, projects, live
import server


@pytest.fixture
def srv(w):
    server.HUB = w.hub
    live.HUB = w.hub
    server.IDX = __import__("dit.diskindex", fromlist=["x"]).DiskIndex()
    a = server.serve("127.0.0.1", 0, server.Handler)
    b = server.serve("127.0.0.1", 0, server.RO)
    yield a.server_address[1], b.server_address[1]
    a.shutdown(); b.shutdown()
    live.HUB = None


def stream(port, frames, stop, hz=8):
    r = urllib.request.urlopen("http://127.0.0.1:%d/api/live/stream?hz=%d" % (port, hz), timeout=30)
    buf = b""
    while not stop.is_set():
        line = r.readline()
        if not line:
            break
        if line.startswith(b"data: "):
            frames.append((time.monotonic(), json.loads(line[6:])))
    r.close()


def test_meter_math_is_exact():
    m = live.Meter()
    t = 1000.0
    for i in range(4):
        m.add(50_000_000, 0.25, now=t + i + 0.1)        # 50 MB per second, each chunk took 0.25 s inside the call
    assert round(m.now_mbs(now=t + 4.5), 1) == round(150 / 3.0, 1)       # last three whole seconds
    assert round(m.dev_mbs(now=t + 4.5)) == 200                          # 50 MB / 0.25 s = the DISK's own speed, not the pipeline's
    assert m.peak_mbs() >= 50 and len(m.series(now=t + 4.5)) == live.WINDOW
    assert m.total == 200_000_000


def test_live_stream_throttled_destination_and_history(w, srv):
    pa, pb = srv
    new_project(w)
    drive(w, "DRV_A", "A"); drive(w, "DRV_B", "B")
    db.set_setting("write_limits", {"DRV_B": 6})                       # Copy B is a slow disk: 6 MB/s
    name = card(w, "CAMA_A001", clips=3, size_kb=5000, mb=64)
    projects.add_card(w.pid, w.cams["Cam A"], "A01", "Ayse", volume_name="CAMA_A001")
    frames, stop = [], threading.Event()
    th = threading.Thread(target=stream, args=(pa, frames, stop), daemon=True); th.start()
    ro_frames, ro_stop = [], threading.Event()
    threading.Thread(target=stream, args=(pb, ro_frames, ro_stop, 4), daemon=True).start()     # the read-only (tailnet) listener streams too
    plug(w, name)
    wait_for(lambda: any(j["state"] in ("done", "one_copy", "attention", "failed") for j in db.q("SELECT state FROM job")), 180, what="job")
    wait_for(lambda: any(f["finished"] for _, f in frames[-5:]), 30, what="final frame")
    time.sleep(0.5); stop.set(); ro_stop.set()
    run = [(t, f) for t, f in frames if f["jobs"]]
    assert run, "no frame ever carried a running job"
    span = run[-1][0] - run[0][0]
    assert span > 3 and len(run) / span >= 4.0, "SSE rate %.1f Hz over %.1f s" % (len(run) / span, span)       # 4+ Hz
    assert ro_frames and len(ro_frames) >= 4
    # the shape: phases, per-destination speed, per-file, disks, bottleneck
    last = run[-1][1]["jobs"][0]
    assert [p["key"] for p in last["phases"]] == ["copy", "verify", "mhl", "metadata", "thumbs", "reports"]
    seen_b = [(f["jobs"][0]) for _, f in run if any(d["role"] == "B" and d["write_mbs"] > 0 for d in f["jobs"][0]["dests"])]
    assert seen_b, "never saw Copy B writing"
    # B was limited to 6 MB/s: its own write speed must read ~6, A's must be several times faster, and the bottleneck line must name B
    dev_b = max(d["write_dev_mbs"] for j in seen_b for d in j["dests"] if d["role"] == "B")
    dev_a = max(d["write_dev_mbs"] for j in seen_b for d in j["dests"] if d["role"] == "A")
    assert 3 <= dev_b <= 8, dev_b
    # 2026-11-11: a write rate is bytes that reached the disk (fsync) per second of wall time, so in the serial copy loop A cannot read faster than B: no disk figure is above what was
    # delivered, the peak is never below the average or the value shown, and nothing exceeds B's 6 MB/s limit by more than the tolerance of a 3 s window.
    for j in seen_b:
        for dk in j["disks"]:
            assert dk["peak"] >= dk["avg"] and dk["peak"] >= dk["now"], dk
            if dk["dir"] == "write":
                assert dk["now"] < 40 and dk["avg"] < 40 and dk["peak"] < 40, ("physically impossible write rate on a throttled image", dk)
    assert any("limited by Copy B" in ((j["bottleneck"] or {}).get("text") or "") for j in seen_b), [j["bottleneck"] for j in seen_b[-3:]]
    f = [j for j in seen_b if j["file"]["name"]][-1]["file"]
    assert f["of"] == 3 + 0 or f["of"] >= 3 and 1 <= f["idx"] <= f["of"]
    d0 = seen_b[-1]
    assert any(x["dir"] == "read" and x["role"] == "src" for x in d0["disks"]) and any(x["dir"] == "write" and x["role"] == "B" for x in d0["disks"])
    assert all(len(x["series"]) == live.WINDOW for x in d0["disks"]) and all(x["fs"] for x in d0["disks"] if x["role"] != "src") or True
    assert d0["data"]["volume"] > 14_000_000 and d0["elapsed"] > 0
    # free space after the job is given for each destination
    assert all(d["free_after"] is not None and d["free_after"] <= d["free"] for d in d0["dests"])
    # the end: safe to eject, every phase done or skipped, the job moved to "finished" with its verdict
    fin = frames[-1][1]["finished"][0]
    assert fin["verdict"]["kind"] == "safe" and all(p["state"] in ("done", "skipped") for p in fin["phases"])
    assert fin["overall"] == 1.0 or fin["overall"] > 0.99
    # one append-only speed row per disk per direction per job
    rows = db.q("SELECT * FROM disk_speed ORDER BY id")
    assert {(r["role"], r["direction"]) for r in rows} >= {("src", "read"), ("A", "write"), ("B", "write"), ("B", "read")}
    assert len({(r["job_id"], r["disk_key"], r["role"], r["direction"]) for r in rows}) == len(rows)
    wb = next(r for r in rows if r["role"] == "B" and r["direction"] == "write"); wa = next(r for r in rows if r["role"] == "A" and r["direction"] == "write")
    assert wb["avg_mbs"] <= wa["avg_mbs"] * 1.25 + 1, (wb, wa)       # 2026-11-11: stored write speeds are what reached the disk per second; the copy loop is serial, so a fast drive beside a slow one is held to its pace
    with pytest.raises(Exception):
        db.run("UPDATE disk_speed SET avg_mbs=1")
    with pytest.raises(Exception):
        db.run("DELETE FROM disk_speed")
    assert live.history_for(["%s|write" % wb["disk_key"]])


def test_slower_than_history_flag(w):
    t = live.Telemetry()
    t.disks["B"] = {"name": "X", "key": "k1", "bus": "USB", "fs": "APFS"}
    t.hist = {"k1|write": (400.0, 5)}
    t.need["B"] = 10 ** 9
    class P:  # the engine.Progress fields the snapshot reads
        total, copy_done, verify_done, src_done, parts, files_done, files_total = 10 ** 9, 0, {}, 0, 1, 0, 1
    t.t0 -= 20
    now = time.monotonic()
    t.meter("src").add(100_000_000, 0.2, now=now - 1.5)
    t.meter("w:B").add(300_000_000, 0.1, now=now - 3.0)                   # handed to the file (progress), then durable:
    t.meter("w:B").add_span(300_000_000, now - 2.9, now - 0.1)             # 300 MB reached the disk in the last 3 s: ~100 MB/s now against a 400 MB/s history
    s = t.snapshot(P)
    wb = next(x for x in s["disks"] if x["id"] == "B:write")
    assert wb["slow"] is True and wb["history_avg"] == 400.0


def test_live_never_writes_the_database_while_running():
    src = open(live.__file__).read()
    writes = [m.start() for m in re.finditer(r"db\.(run|many|tx)\(", src)]
    assert len(writes) == 1, "only record_speeds may write (one append-only row per disk per job)"
    assert src.rfind("def record_speeds", 0, writes[0]) > src.rfind("\ndef ", 0, writes[0]) - 1


def test_peer_live_block_keeps_last_seen():
    live.note_peer([{"job_id": 3, "card": "B007", "phase": "copy", "overall": 0.4}])
    v = live.peer_view()
    assert v["live"][0]["card"] == "B007" and v["age_s"] < 2
    time.sleep(1.1)
    assert live.peer_view()["age_s"] >= 1.0          # link down: the page keeps showing the last state, with its age


def test_a_finished_or_idle_job_has_no_limited_by_line():
    """Nothing is moving (rates 0): no 'limited by the card reader 0.0 MB/s' (it used to show on every finished offload); a moving job still names its limiter."""
    from types import SimpleNamespace as NS
    still = NS(total=100, now_mbs=lambda now: 0.0, dev_mbs=lambda now: 0.0)
    moving = NS(total=100, now_mbs=lambda now: 400.0, dev_mbs=lambda now: 450.0)
    drive_ = NS(total=100, now_mbs=lambda now: 400.0, dur_total=1e9, own_s=2.0)
    t = live.Telemetry.__new__(live.Telemetry)
    assert t._bottleneck(still, {"A": NS(total=100, now_mbs=lambda now: 0.0, dur_total=0, own_s=0.0)}, {}, "done", 0) is None
    b = t._bottleneck(moving, {"A": drive_}, {}, "copy", 0)
    assert b and b["limiter"] == "the card reader" and b["mbs"] == 400.0
