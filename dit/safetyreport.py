"""Card safety lines in the reports (spec section 8): decode check, clip and reel gaps, cleared to format.
Text is plain; the renderers html-escape it. New CSV cells pass guard_cell (a cell that starts with = + - @ tab or CR gets a leading apostrophe)."""
from __future__ import annotations
import csv, io, json
from . import db, clearance, clipmeta, gaps, safetyutil

_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def guard_cell(v):
    s = "" if v is None else str(v)
    return ("'" + s) if s.startswith(_FORMULA) else s


def _fmt_ts(ts):
    return "%s %s" % (clearance._short_date(ts), (ts or "")[:4] if False else "") if False else ts or ""


def _nice(ts):
    try:
        import time
        return time.strftime("%-d %b %Y %H:%M", time.strptime((ts or "")[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return ts or ""


def cleared_text(job_id):
    """-> (short word, full sentence). The word is one of: Yes, Not yet, Withdrawn, No longer valid, Disputed, Before checks, Not ready."""
    job = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    if not job or job["state"] != "done":
        return "Not ready", "Not ready: the copies are not verified yet"
    s = clearance.status_of(job_id)
    eff = s["eff"]
    n = eff["newest"]
    if s["status"] == "none":
        return "Not yet", "Not yet"
    who = ", ".join(json.loads(n["who_json"])) + safetyutil.entered_by(n["via"])
    if s["status"] == "cleared":
        sk = json.loads(n["skipped_json"] or "[]")
        extra = ""
        if sk:
            names = {"card.not_here": "card check", "card.recheck_unfinished": "card check", "decode.pending": "decode check", "meta.pending": "clip details"}
            extra = "; signed without: %s (reason: %s)" % (", ".join(sorted({names.get(x, x) for x in sk})), n["skip_reason"])
        return "Yes", "Yes: %s, %s (%s)%s" % (who, _nice(n["ts"]), n["host"] or "this Mac", extra)
    if s["status"] == "withdrawn":
        return "Withdrawn", "Withdrawn %s by %s: %s" % (_nice(n["ts"]), who, n["note"])
    if s["status"] == "invalid":
        return "No longer valid", "No longer valid: %s (signed by %s)" % (s["reason"], who)
    if s["status"] == "disputed":
        return "Disputed", "Two people disagree about this card (%s)" % who
    return "Before checks", "Recorded before the clearance checks existed: %s (not counted as cleared)" % who


def gap_line(job_id):
    cg = gaps.card_gaps(job_id)
    if not cg:
        return "No gap information"
    j = db.one("SELECT project_id FROM job WHERE id=?", (job_id,))
    res = gaps.compute(j["project_id"])
    expl = sum(1 for c in res["cameras"] for g in c["clip_gaps"] + c["reel_gaps"] + c.get("title_gaps", []) if not g["open_keys"])
    miss = 0
    for x in res.get("expected_all", []):
        miss += len([m for m in x["missing"] if m not in x["explained"]])
    seq = len(cg.get("title", []))
    return "%d clip gap%s, %d reel gap%s, %d expected card%s missing (open); %d explained%s" % (len(cg["clip"]), "" if len(cg["clip"]) == 1 else "s", len(cg["reel"]), "" if len(cg["reel"]) == 1 else "s", miss, "" if miss == 1 else "s", expl,
                                                                                          ("; %d card sequence break%s (unexplained)" % (seq, "" if seq == 1 else "s")) if seq else "")


def explained_line(g):
    x = g["explained"]
    return "%s Explained by %s, %s: %s%s" % (g["text"], x["who"], _nice(x["ts"]), x["note"], safetyutil.entered_by(x.get("via")))


def sequence_section(project_id):
    """Every card-title sequence break of the project, for each day report and project summary: unexplained first (amber), then the explained ones with who, when and why.
    The warning belongs to its project and never expires, so it is in every later report until a reason is entered. -> a report section dict, or None when the project has none."""
    res = gaps.compute(project_id)
    open_, done = [], []
    for c in res["cameras"]:
        for g in c.get("title_gaps", []):
            (done if g["explained"] else open_).append(g)
    if not open_ and not done:
        return None
    paras = ["Unexplained: " + g["text"] for g in open_] + [explained_line(g) for g in done]
    return {"h": "Camera sequence breaks (%d unexplained, %d explained)" % (len(open_), len(done)), "paras": paras}


def kv_rows(job_id):
    c = clipmeta.counts_of(clipmeta._recs_of(job_id))
    return [("Decode check", clipmeta.summary_line(c) or "Not checked"), ("Clip and reel gaps", gap_line(job_id)), ("Cleared to format in the camera", cleared_text(job_id)[1])]


def failed_flags(job_id):
    out = []
    for r in clipmeta._recs_of(job_id):
        st, txt = clipmeta.clip_state(r)
        if st == "failed":
            out.append("%s did not decode: %s" % (r.get("file"), txt or "unreadable"))
    return out


def section(job_id, with_kv=True):
    """The 'Card safety' section of the card report. with_kv=False leaves out the decode / gaps / cleared lines (the report summary already says them: each fact once)."""
    recs = clipmeta._recs_of(job_id)
    bad = []
    for r in recs:
        st, txt = clipmeta.clip_state(r)
        if st in ("failed", "warn"):
            d = r.get("decode") or {}
            bad.append([r.get("file"), (d.get("first") or {}).get("state") or "", (d.get("last") or {}).get("state") or "", txt or ""])
    paras = []
    cg = gaps.card_gaps(job_id) or {"clip": [], "reel": [], "title": []}
    for g in cg["clip"] + cg["reel"]:
        paras.append(g["text"])
    for g in cg.get("title", []):
        paras.append("Unexplained: " + g["text"])
    j = db.one("SELECT * FROM job WHERE id=?", (job_id,))
    res = gaps.compute(j["project_id"])
    from . import takes
    ck = takes.card_key(j)
    for c in res["cameras"]:
        for g in c["clip_gaps"] + c["reel_gaps"] + c.get("title_gaps", []):
            if g["explained"] and g.get("kind") == "title":
                if ck in g.get("touches_keys", ()):
                    paras.append(explained_line(g))
            elif g["explained"]:
                paras.append("Explained: %s (%s, %s): %s%s" % (g["text"], g["explained"]["who"], g["explained"]["ts"], g["explained"]["note"], safetyutil.entered_by(g["explained"].get("via"))))
    hist = []
    for h in clearance._history(job_id):
        hist.append("%s %s by %s%s: %s%s" % (h["ts"], "signed" if h["kind"] == "sign" else "withdrawn", ", ".join(h["who"]), h["entered_by"], h["note"] or "",
                    ("; signed without: " + ", ".join(h["skipped"]) + " (reason: " + (h["skip_reason"] or "") + ")") if h["skipped"] else ""))
    sec = {"h": "Card safety", "kv": (kv_rows(job_id) + [("Sync sound", "see the sync report (information only)")]) if with_kv else []}
    if bad:
        sec["table"] = {"cols": ["Clip", "First frame", "Last frame", "Message"], "rows": bad}
    if paras or hist:
        sec["paras"] = (paras or ["No open gaps."]) + (["Sign-off history:"] + hist if hist else [])
    return sec


def day_columns(day_id):
    """-> {job_id: 'Yes' / 'Not yet' ...} and the totals line for the day report."""
    out, cleared, verified = {}, 0, 0
    for j in db.q("SELECT id, state FROM job WHERE day_id=? ORDER BY id", (day_id,)):
        w, _ = cleared_text(j["id"])
        out[j["id"]] = w
        if j["state"] == "done":
            verified += 1
            cleared += 1 if w == "Yes" else 0
    return out, cleared, verified


def card_safety_csv(day_id):
    """card_safety.csv for the Resolve hand-off folder."""
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_ALL)
    w.writerow(["job", "camera", "card", "cleared_by", "cleared_at", "status", "decode_failed", "gaps_open", "gaps_explained"])
    for j in db.q("SELECT j.id, j.card_label, c.label cam FROM job j LEFT JOIN camera c ON c.id=j.camera_id WHERE j.day_id=? ORDER BY j.id", (day_id,)):
        word, _ = cleared_text(j["id"])
        n = clearance.status_of(j["id"])["eff"]["newest"]
        by = ", ".join(json.loads(n["who_json"])) + safetyutil.entered_by(n["via"]) if n and word == "Yes" else ""
        cnt = clipmeta.job_counts(j["id"]) or {}
        cg = gaps.card_gaps(j["id"]) or {"count": 0}
        w.writerow([guard_cell(x) for x in (j["id"], j["cam"], j["card_label"], by, n["ts"] if n and word == "Yes" else "", word, cnt.get("failed", ""), cg["count"], "")])
    return buf.getvalue().encode()
