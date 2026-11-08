"""End-to-end on REAL board clips, in a private sandbox instance (never the live servers): the slate reader runs first (real Vision OCR; or a finished run's OCR pass is reused), then the chosen AI
(dit/slateai.py: claude / gemini / openai / local, by CLI or API) reads what the reader could not, then the result is scored against the hand-labelled manifest.

  python tests/e2e_slate_agents_real.py <work dir> <clips dir with manifest.json> [--reuse <finished run dir>] [--provider claude] [--mode cli] [--only name,name]
Truth in the manifest: a string = written on the board; null = nothing written (any fill is a WRONG fill); "?" = on the board but not legible even by eye (not scored).
Scoring per field the OCR left empty: agent filled = correct / wrong; agent suggested = suggested-right / suggested-wrong; neither = left empty. API-key modes are never run here (paid calls need his go)."""
from __future__ import annotations
import json, os, shutil, sys, threading, time

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CODE)
work, clips_dir = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.makedirs(work, exist_ok=True)
os.environ.setdefault("DIT_SLATE_AGENT", "0")
from dit import config, db, role, node, meta, slatereader, slateagent, slateai   # noqa: E402

config.DATA, config.STATE_DIR = os.path.join(work, "data"), os.path.join(work, "state")
os.environ["DIT_SLATE_AGENT_SCRATCH"] = os.path.join(work, "scratch")
REUSE = sys.argv[sys.argv.index("--reuse") + 1] if "--reuse" in sys.argv else None
PROVIDER = sys.argv[sys.argv.index("--provider") + 1] if "--provider" in sys.argv else "claude"
MODE = sys.argv[sys.argv.index("--mode") + 1] if "--mode" in sys.argv else "cli"
if REUSE:
    shutil.copytree(os.path.join(os.path.abspath(REUSE), "data"), config.DATA)
role.reset_cache(); node.reset_cache(); role.seed("primary")
config.ensure_dirs()
db._path = None; db._local = threading.local()
db.init(os.path.join(config.DATA, "dit.db"))
db.set_setting("slate_agent_fill", True)
db.set_setting("slate_ai_provider", PROVIDER)
db.set_setting("slate_ai_mode", MODE)

man = json.load(open(os.path.join(clips_dir, "manifest.json")))
only = set(sys.argv[sys.argv.index("--only") + 1].split(",")) if "--only" in sys.argv else None
names = [n for n in sorted(man) if os.path.isfile(os.path.join(clips_dir, n)) and (not only or n.replace(".mp4", "") in only)]
ocr_report = {}
if REUSE:
    jid = db.one("SELECT MIN(id) i FROM job")["i"]
    for k in ("slate_suggest", "slate_agent", "slate_claim"):
        db.run("UPDATE clip SET meta_json=json_remove(meta_json,'$.%s')" % k)
else:
    pid = db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", ("2026-11-E2E-SLATES", "T", db.now()))
    did = db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, 1, "2026-11-08"))
    cam = db.run("INSERT INTO camera(project_id,label,brand,model) VALUES(?,?,?,?)", (pid, "Cam A", "Sony", "FX6"))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,camera_id,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, "done", db.now(), "CARD_E2E", "E2E001", cam, "E2E001", "xxh64", len(names), 1, 1, "/nowhere"))
    db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?)", (jid, "A", os.path.dirname(clips_dir), "complete", os.path.basename(clips_dir), len(names)))
    t0 = time.time()
    for n in names:
        p = os.path.join(clips_dir, n)
        tech = meta.probe(p)
        db.run("INSERT INTO clip(job_id,rel,meta_json,thumb) VALUES(?,?,?,?)", (jid, n, json.dumps({"technical": tech, "file": n}), None))
        res = slatereader.read_clip(p, tech)
        filled = slatereader.apply(jid, n, res) if res else []
        ocr_report[n] = {"found": bool(res), "ocr_filled": filled}
        print("read %-40s found=%s ocr_filled=%s (%ds)" % (n, bool(res), filled, time.time() - t0), flush=True)

print("pending:", len(slateagent.pending(100)), "provider", PROVIDER, MODE, flush=True)
t1 = time.time()
summary = slateai.run_once(max_clips=60)
print("run: ok=%s why=%s clips=%s in %ds" % (summary.get("ok"), summary.get("why"), summary.get("clips"), time.time() - t1), flush=True)
for r in summary.get("results", []):
    print("  ", json.dumps({k: v for k, v in r.items() if k in ("clip", "result", "clear", "unsure", "why", "note")})[:360], flush=True)

# ---- score
tot = {"fields_left_empty_by_ocr": 0, "agent_correct": 0, "agent_wrong": 0, "suggested_right": 0, "suggested_wrong": 0, "left_empty": 0, "unscored_truth": 0, "ocr_correct": 0, "ocr_wrong": 0,
       "real_fields_total": 0, "real_fields_left_empty": 0}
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
        real = tv not in (None, "?")
        tot["real_fields_total"] += 1 if real else 0
        if e and src == "slate":
            tot["ocr_correct" if e["v"] == tv else "ocr_wrong"] += 1
            row["fields"][f] = "ocr:%s (%s)" % (e["v"], "right" if e["v"] == tv else "WRONG")
            continue
        tot["fields_left_empty_by_ocr"] += 1
        tot["real_fields_left_empty"] += 1 if real else 0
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
json.dump({"provider": PROVIDER, "mode": MODE, "totals": tot, "rows": rows, "ocr": ocr_report, "run": summary}, open(os.path.join(work, "results.json"), "w"), indent=1, default=str)
print(json.dumps(tot, indent=1))
for row in rows:
    print(row["clip"], row["fields"])
