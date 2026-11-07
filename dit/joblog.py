"""The per-job log: everything that happened to one job, in time order, as plain text a person can read or send (events, audit lines of this job,
per-copy state and reasons, files that did not verify, alerts)."""
from __future__ import annotations
import json, os
from . import config, db


def build(job_id):
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not j:
        raise KeyError("no such job")
    lines = []
    head = ["Job %d: %s (%s)" % (job_id, j.get("card_label") or j["source_name"], j["state"]), "Reason: %s" % (j.get("reason") or "-"), "Source: %s" % (j.get("source_path") or "-"),
            "Created %s, started %s, finished %s" % (j.get("created"), j.get("started") or "-", j.get("finished") or "-"), "Checksum %s, files %s, bytes %s" % (j["algo"], j["total_files"], j["total_bytes"]), ""]
    for e in db.q("SELECT ts, kind, text FROM event WHERE job_id=? ORDER BY id", (job_id,)):
        lines.append((e["ts"] or "", "event  %-14s %s" % (e["kind"], e["text"] or "")))
    p = os.path.join(config.DATA, "logs", "audit.jsonl")
    if os.path.exists(p):
        with open(p, errors="replace") as f:
            for ln in f:
                if '"job"' not in ln:
                    continue
                try:
                    a = json.loads(ln)
                except ValueError:
                    continue
                if a.get("job") == job_id or a.get("job_id") == job_id:
                    lines.append((str(a.get("ts") or a.get("t") or ""), "audit  %-14s %s" % (a.get("event") or a.get("kind") or "", json.dumps({k: v for k, v in a.items() if k not in ("h", "prev", "ts", "t", "event", "kind", "job")}, default=str)[:300])))
    for a in db.q("SELECT created, level, text FROM alert WHERE job_id=? ORDER BY id", (job_id,)):
        lines.append((a["created"] or "", "alert  %-14s %s" % (a["level"], a["text"])))
    lines.sort(key=lambda x: x[0])
    body = ["%s  %s" % (t[:19].replace("T", " "), x) for t, x in lines]
    cp = ["", "Copies:"]
    for d in db.q("SELECT role, state, reason, verified_files, mhl_ok, mhl_path, root, rel_dir FROM job_dest WHERE job_id=? ORDER BY role", (job_id,)):
        cp.append("  Copy %s  %s  %s/%s files verified  MHL %s %s%s" % (d["role"], d["state"], d["verified_files"], j["total_files"], {1: "ok", 0: "FAILED", None: "not run"}[d["mhl_ok"]],
                                                                        os.path.basename(d["mhl_path"] or "-"), ("  (%s)" % d["reason"]) if d.get("reason") else ""))
    bad = db.q("SELECT rel, role, state, error FROM job_file_dest WHERE job_id=? AND state NOT IN ('verified','pending') ORDER BY rel LIMIT 200", (job_id,))
    if bad:
        cp += ["", "Files not verified:"] + ["  %s  copy %s  %s  %s" % (b["rel"], b["role"], b["state"], b["error"] or "") for b in bad]
    return "\n".join(head + (body or ["(no events recorded)"]) + cp) + "\n"
