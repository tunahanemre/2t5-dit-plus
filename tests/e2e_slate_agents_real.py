"""End-to-end on REAL board clips, in a private sandbox instance (never the live servers): the slate reader runs first (real Vision OCR), then a server on a random loopback port,
then bin/slate-agent-run with the REAL `claude -p --model sonnet`, then the result is scored against the hand-labelled manifest.

  python tests/e2e_slate_agents_real.py <work dir> <clips dir with manifest.json> [--skip-read] [--only name,name]
Truth in the manifest: a string = written on the board; null = nothing written (any fill is a WRONG fill); "?" = on the board but not legible even by eye (not scored).
Scoring per field the OCR left empty: agent filled = correct / wrong; agent suggested = suggested-right / suggested-wrong; neither = left empty."""
from __future__ import annotations
import hashlib, json, os, subprocess, sys, threading, time

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
work, clips_dir = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.makedirs(work, exist_ok=True)
os.environ.setdefault("DIT_SLATE_AGENT", "0")
from dit import config, db, role, node, meta, slatereader, slateagent, proxy, door   # noqa: E402

config.DATA, config.STATE_DIR = os.path.join(work, "data"), os.path.join(work, "state")
role.reset_cache(); node.reset_cache(); role.seed("primary")
config.ensure_dirs()
db._path = None; db._local = threading.local()
db.init(os.path.join(config.DATA, "dit.db"))
db.set_setting("slate_agent_fill", True)

man = json.load(open(os.path.join(clips_dir, "manifest.json")))
only = None
if "--only" in sys.argv:
    only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
names = [n for n in sorted(man) if os.path.isfile(os.path.join(clips_dir, n)) and (not only or n.replace(".mp4", "") in only)]

pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-E2E-SLATES", "T", db.now()))
did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-08"))
cam = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam A", "Sony", "FX6"))
jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,camera_id,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (pid, did, "done", db.now(), "CARD_E2E", "E2E001", cam, "E2E001", "xxh64", len(names), 1, 1, "/nowhere"))
db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?)", (jid, "A", os.path.dirname(clips_dir), "complete", os.path.basename(clips_dir), len(names)))
t0 = time.time()
ocr_report = {}
for n in names:
    p = os.path.join(clips_dir, n)
    tech = meta.probe(p)
    db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?)", (jid, n, json.dumps({"technical": tech, "file": n}), None))
    if "--skip-read" in sys.argv:
        continue
    res = slatereader.read_clip(p, tech)
    filled = slatereader.apply(jid, n, res) if res else []
    ocr_report[n] = {"found": bool(res), "ocr_filled": filled}
    print("read %-40s found=%s ocr_filled=%s (%ds)" % (n, bool(res), filled, time.time() - t0), flush=True)

import server  # noqa: E402
server.HUB = type("H", (), {"live": True, "running": {}, "vols": {}})()
httpd = server.serve("127.0.0.1", 0, server.Handler)
port = httpd.server_address[1]
tok = door.issue("dit", "full")
os.makedirs(os.path.join(config.STATE_DIR, "door"), exist_ok=True)
fd = os.open(os.path.join(config.STATE_DIR, "door", "dit.token"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, tok.encode()); os.close(fd)
print("pending:", [x["clip_name"] for x in slateagent.pending(100)], flush=True)

env = {**os.environ, "DIT_DOOR_URL": "http://127.0.0.1:%d" % port, "DIT_STATE_DIR": config.STATE_DIR, "DIT_SLATE_AGENT_SCRATCH": os.path.join(work, "scratch")}
r = subprocess.run([sys.executable, os.path.join(CODE, "bin", "slate-agent-run"), "--max-clips", "60"], env=env, text=True, capture_output=True, timeout=7200)
print(r.stdout[-6000:], r.stderr[-1500:], flush=True)

# ---- score
tot = {"fields_left_empty_by_ocr": 0, "agent_correct": 0, "agent_wrong": 0, "suggested_right": 0, "suggested_wrong": 0, "left_empty": 0, "unscored_truth": 0, "ocr_correct": 0, "ocr_wrong": 0}
rows = []
for n in names:
    c = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, n))
    m = json.loads(c["meta_json"])
    user, sug = m.get("user") or {}, (m.get("slate_suggest") or {}).get("fields") or {}
    truth = man[n] or {"scene": None, "shot": None, "take": None}
    row = {"clip": n, "fields": {}}
    for f in ("scene", "shot", "take"):
        tv, e = truth.get(f), user.get(f)
        src = (e or {}).get("src") or ""
        if e and src == "slate":
            tot["ocr_correct" if e["v"] == tv else "ocr_wrong"] += 1
            row["fields"][f] = "ocr:%s (%s)" % (e["v"], "right" if e["v"] == tv else "WRONG")
            continue
        tot["fields_left_empty_by_ocr"] += 1
        if tv == "?":
            tot["unscored_truth"] += 1
        if e and src.startswith("agent:"):
            ok = (e["v"] == tv)
            tot["agent_correct" if ok else "agent_wrong"] += 1
            row["fields"][f] = "FILLED %s (%s)" % (e["v"], "right" if ok else "WRONG, truth %s" % tv)
        elif f in sug:
            ok = (sug[f] == tv)
            tot["suggested_right" if ok else "suggested_wrong"] += 1
            row["fields"][f] = "suggested %s (%s)" % (sug[f], "would be right" if ok else "would be wrong, truth %s" % tv)
        else:
            tot["left_empty"] += 1
            row["fields"][f] = "empty (truth %s)" % tv
    rows.append(row)
json.dump({"totals": tot, "rows": rows, "ocr": ocr_report, "runner_stdout": r.stdout}, open(os.path.join(work, "results.json"), "w"), indent=1)
print(json.dumps(tot, indent=1))
for row in rows:
    print(row["clip"], row["fields"])
httpd.shutdown()
