"""Objects in reports, the project object index, NLE keywords and automatic report refresh (spec 7, wave 5).

Reads the SHOWN run of each clip (locate_store.shown_run) and applies the wave-0 display gates (locate_vocab.DISPLAY_GATE / OFF_LABELS):
  - clapperboard: "found" (surfaced as a normal label and in the Slate & chart flags block)
  - color chart:  "possible" (always labelled "color chart (possible)" / keyword "possible color chart", never bare "color chart" or "color chart found")
  - gray card:    off (never shown)
Nothing here writes media, reads a card, deletes a file or spawns a process."""
from __future__ import annotations
import html
import json
import os
import urllib.parse

from . import db, locate, locate_store as S, locate_vocab as V, proxy

WORDING = "AI-estimated, not verified. Not found is not proof of absence."
ENGINE_NAME = "locate-anything %s" % V.VOCAB_VERSION
VIDEO_EXTS = (".mov", ".mp4", ".mxf", ".avi", ".braw", ".r3d", ".ari", ".arx", ".mts", ".m2ts", ".mkv")
TOP_CELL = 6
PDF_NAMES_CAP = 20


def display_label(label: str) -> str | None:
    if not label or label in V.OFF_LABELS:
        return None
    if V.DISPLAY_GATE.get(label) == "possible":
        return "%s (possible)" % label
    return label


def keyword_label(label: str) -> str | None:
    if not label or label in V.OFF_LABELS:
        return None
    if V.DISPLAY_GATE.get(label) == "possible":
        return "possible %s" % label
    return label


def _canonical_rel(job_id: int, rel: str) -> str:
    try:
        members, _tk, _m = proxy.take_of(int(job_id), rel)
        return members[0] if members else rel
    except Exception:                                                           # noqa: BLE001
        return rel


def _is_video_row(job_id: int, rel: str) -> bool:
    r = db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (int(job_id), rel))
    m = json.loads(r["meta_json"] or "{}") if r and r.get("meta_json") else {}
    t = m.get("technical") or {}
    if t.get("width") or t.get("height") or t.get("raw_family") or str(t.get("codec") or "").lower() in ("braw", "r3d", "arriraw"):
        return True
    if m.get("sound"):
        return False
    return str(rel or "").lower().endswith(VIDEO_EXTS)


def _tags_for_shown(job_id: int, rel: str, run: dict, st: dict) -> list[dict]:
    tags = S.tags_of(job_id, rel)
    lc = db.one("SELECT run_id FROM locate_clip WHERE job_id=? AND rel=?", (job_id, rel))
    if (not lc or lc["run_id"] != run["run_id"]) and (st["covered"] > 0 or tags):
        S.rebuild_tags(job_id, rel)
        tags = S.tags_of(job_id, rel)
    out = []
    for t in tags:
        lab = t["label"]
        disp = display_label(lab)
        if not disp:
            continue
        out.append({
            "label": lab,
            "display": disp,
            "keyword": keyword_label(lab),
            "frames": int(t["frames"] or 0),
            "of_frames": int(t["of_frames"] or 0),
            "max_count": int(t["max_count"] or 0),
            "gate": V.DISPLAY_GATE.get(lab),
        })
    return out


def clip_info(job_id: int, rel: str) -> dict:
    """Facts of ONE clip for reports and exports, from its shown run."""
    jid = int(job_id)
    rel0 = _canonical_rel(jid, rel)
    sh = S.shown_run(jid, rel0)
    if sh is None:
        vid = _is_video_row(jid, rel0)
        return {
            "job_id": jid, "rel": rel0, "name": os.path.basename(rel0), "video": vid,
            "state": "not_analyzed" if vid else "not_video",
            "pct": None, "covered": 0, "frames_total": 0, "errors": 0,
            "labels": [], "flags": [],
            "coverage_text": "not analyzed yet" if vid else "",
            "objects_text": "not analyzed yet" if vid else "",
            "cell": "not analyzed yet" if vid else "",
        }
    run, st = sh
    if st["failed"]:
        return {
            "job_id": jid, "rel": rel0, "name": os.path.basename(rel0), "video": True,
            "state": "failed",
            "pct": 0.0, "covered": 0, "frames_total": st["frames_total"], "errors": st["errors"],
            "labels": [], "flags": [],
            "coverage_text": "not analyzed yet (failed)",
            "objects_text": "not analyzed yet",
            "cell": "not analyzed yet",
        }
    labs = _tags_for_shown(jid, rel0, run, st)
    has_work = st["covered"] > 0 or bool(labs) or int(st.get("non_error") or 0) > 0
    pct = float(st["pct"] or 0.0)
    complete = bool(st["complete"])
    if complete and round(pct) >= 100:
        cov = "analyzed 100% of frames"
    elif (pct > 0 or has_work) and round(pct) == 0:
        cov = "analyzed <1% of frames"
    else:
        cov = "analyzed %d%% of frames" % round(pct)
    if st["errors"]:
        cov += " (%d failed)" % st["errors"]
    if labs:
        top = ", ".join("%s (%d/%d)" % (x["display"], x["frames"], x["of_frames"]) for x in labs[:TOP_CELL])
        if len(labs) > TOP_CELL:
            top += " +%d more" % (len(labs) - TOP_CELL)
    else:
        top = "no objects found" if st["covered"] > 0 else "not analyzed yet"
    seen = {x["label"] for x in labs}
    flags = []
    if "clapperboard" in seen:
        flags.append("clapperboard found")
    if "color chart" in seen:
        flags.append("possible color chart")
    cell = top if (complete and round(pct) >= 100 and has_work) else ("%s · %s" % (top, cov) if has_work else "not analyzed yet")
    return {
        "job_id": jid, "rel": rel0, "name": os.path.basename(rel0), "video": True,
        "state": "complete" if complete else ("partial" if has_work else "not_analyzed"),
        "pct": pct, "covered": st["covered"], "has_work": has_work, "frames_total": st["frames_total"], "errors": st["errors"],
        "labels": labs, "flags": flags,
        "coverage_text": cov if has_work else "not analyzed yet",
        "objects_text": top,
        "cell": cell,
    }


def clip_cell(job_id: int, rel: str) -> str:
    """Text for the 'Objects' column in Clip / Thumbnail reports and CSV exports."""
    if not job_id:
        return ""
    return clip_info(int(job_id), rel)["cell"]


def clip_keywords(job_id: int, rel: str) -> list[str]:
    """Keywords for ALE / FCPXML / Premiere-Resolve XML / EDL exports. Empty when not analyzed yet or non-video."""
    if not job_id:
        return []
    inf = clip_info(int(job_id), rel)
    if inf["state"] not in ("complete", "partial") or not inf.get("has_work"):
        return []
    return [x["keyword"] for x in inf["labels"] if x.get("keyword")]


def _scope_infos(job_ids: list[int]) -> list[dict]:
    out = []
    for jid in job_ids:
        rels = locate.clip_identities(jid)
        for rel in rels:
            out.append(clip_info(jid, rel))
    return out


def _min_cov() -> float:
    return locate.fnum("locate_report_min_cov", 80.0)


def _scope_rollup(infos: list[dict]) -> dict:
    vids = [x for x in infos if x["video"]]
    analyzed = [x for x in vids if x["state"] in ("complete", "partial") and x.get("has_work")]
    complete = [x for x in analyzed if x["state"] == "complete" and round(x["pct"] or 0) >= 100]
    if not vids:
        return {
            "video_clips": 0, "analyzed_clips": 0, "complete_clips": 0, "avg_pct": 0.0,
            "state": "empty", "banner": None,
            "wording_line": "Objects: no video clips in this scope.",
            "slate_clips": [], "chart_clips": [],
        }
    if not analyzed:
        return {
            "video_clips": len(vids), "analyzed_clips": 0, "complete_clips": 0, "avg_pct": 0.0,
            "state": "not_analyzed",
            "banner": "Objects: not analyzed yet.",
            "wording_line": "Objects: analyzed 0 of %d clips · %s · %s" % (len(vids), ENGINE_NAME, WORDING),
            "slate_clips": [], "chart_clips": [],
        }
    tot_pct = sum((x["pct"] or 0.0) for x in vids) / len(vids)
    partial = (len(complete) < len(vids)) or (tot_pct < _min_cov())
    banner = ("Objects: partial, analyzed %d%% of frames (%d of %d clips)." % (round(tot_pct), len(analyzed), len(vids))) if partial else None
    wording_line = "Objects: analyzed %d of %d clips · %s · %s" % (len(analyzed), len(vids), ENGINE_NAME, WORDING)
    slate_clips = [x["name"] for x in analyzed if "clapperboard found" in x["flags"]]
    chart_clips = [x["name"] for x in analyzed if "possible color chart" in x["flags"]]
    return {
        "video_clips": len(vids),
        "analyzed_clips": len(analyzed),
        "complete_clips": len(complete),
        "avg_pct": round(tot_pct, 1),
        "state": "partial" if partial else "complete",
        "banner": banner,
        "wording_line": wording_line,
        "slate_clips": slate_clips,
        "chart_clips": chart_clips,
    }


def _flags_kv(roll: dict) -> list[tuple[str, str]]:
    if not roll["analyzed_clips"]:
        return []
    n = roll["analyzed_clips"]
    sc, cc = roll["slate_clips"], roll["chart_clips"]
    sc_tail = (", ".join(sc[:10]) + ((" (+%d more)" % (len(sc) - 10)) if len(sc) > 10 else "")) if sc else ""
    cc_tail = (", ".join(cc[:10]) + ((" (+%d more)" % (len(cc) - 10)) if len(cc) > 10 else "")) if cc else ""
    return [
        ("Clapperboard (found)", "%d of %d analyzed clips%s" % (len(sc), n, (": " + sc_tail) if sc_tail else "")),
        ("Color chart (possible)", "%d of %d analyzed clips%s" % (len(cc), n, (" (possible, AI-estimated): " + cc_tail) if cc_tail else "")),
    ]


def _clips_section(infos: list[dict], roll: dict, heading: str = "Objects") -> list[dict]:
    if not roll["video_clips"]:
        return []
    if roll["state"] == "not_analyzed":
        return [{"h": heading, "paras": ["Objects: not analyzed yet.", roll["wording_line"]]}]
    paras = []
    if roll["banner"]:
        paras.append(roll["banner"])
    paras.append(roll["wording_line"])
    rows = []
    for x in infos:
        if not x["video"]:
            continue
        rows.append([x["rel"], x["coverage_text"], x["objects_text"], ", ".join(x["flags"]) or "-"])
    return [{"h": heading, "paras": paras, "kv": _flags_kv(roll), "table": {"cols": ["Clip", "Coverage", "Objects", "Flags"], "rows": rows}}]


def job_sections(job_id: int) -> list[dict]:
    infos = _scope_infos([int(job_id)])
    return _clips_section(infos, _scope_rollup(infos), heading="Objects")


def day_sections(day_id: int) -> list[dict]:
    jids = [r["id"] for r in db.q("SELECT id FROM job WHERE day_id=? ORDER BY id", (int(day_id),))]
    infos = _scope_infos(jids)
    return _clips_section(infos, _scope_rollup(infos), heading="Objects")


def clip_sections(job_id: int, rel: str) -> list[dict]:
    inf = clip_info(int(job_id), rel)
    if not inf["video"]:
        return []
    if inf["state"] in ("not_analyzed", "failed"):
        return [{"h": "Objects", "paras": ["Objects: not analyzed yet.", "Objects: analyzed 0 of 1 clips · %s · %s" % (ENGINE_NAME, WORDING)]}]
    paras = []
    if inf["state"] != "complete" or (inf["pct"] or 0) < _min_cov():
        paras.append("Objects: partial, %s." % inf["coverage_text"])
    paras.append("Objects: analyzed 1 of 1 clips · %s · %s" % (ENGINE_NAME, WORDING))
    kv = [("Coverage", inf["coverage_text"]), ("Objects", inf["objects_text"]), ("Flags", ", ".join(inf["flags"]) or "none")]
    rows = [[x["display"], "%d of %d analyzed frames" % (x["frames"], x["of_frames"])] for x in inf["labels"]]
    sec = {"h": "Objects", "paras": paras, "kv": kv}
    if rows:
        sec["table"] = {"cols": ["Object", "Support"], "rows": rows}
    return [sec]


def _filter_href(label: str) -> str:
    tok = ('object:"%s"' % label) if " " in label else ("object:%s" % label)
    return "/#library?q=" + urllib.parse.quote(tok, safe="")


def _index_data(project_id: int) -> dict:
    from . import takes, visible
    pid = int(project_id)
    proj = db.one("SELECT id, name, status FROM project WHERE id=?", (pid,))
    if not proj or proj.get("status") == "deleted" or pid in visible.deleted_project_ids():
        raise ValueError("no such project: %s. Pick an existing project id" % project_id)
    jrows = db.q("SELECT j.id, j.card_id, j.source_uuid, j.source_name, COALESCE(j.card_label, c.card_label) card_label FROM job j LEFT JOIN card c ON c.id=j.card_id WHERE j.project_id=? ORDER BY j.id", (pid,))
    raw_items = []
    card_lbl = {}
    for jr in jrows:
        jid = jr["id"]
        ckey = str(jr["card_id"]) if jr.get("card_id") else (str(jr["source_uuid"]) if jr.get("source_uuid") else (str(jr["source_name"]) if jr.get("source_name") else ("job:%d" % jid)))
        clabel = jr.get("card_label") or jr.get("source_name") or ("job %d" % jid)
        csums = {r["rel"]: (r["src_hash"] or "") for r in db.q("SELECT rel, src_hash FROM job_file WHERE job_id=?", (jid,))}
        for rel in locate.clip_identities(jid):
            raw_items.append({"card_key": ckey, "rel": rel, "checksum": csums.get(rel, ""), "job_id": jid})
            card_lbl[(jid, rel)] = clabel
    deduped = sorted(takes.dedupe_by_card(raw_items), key=lambda r: (r["job_id"], r["rel"]))
    infos = [clip_info(r["job_id"], r["rel"]) for r in deduped]
    base_counts: dict[str, int] = {}
    for x in infos:
        if x["video"]:
            b = os.path.basename(x["rel"])
            base_counts[b] = base_counts.get(b, 0) + 1

    def _disp_name(k: tuple[int, str]) -> str:
        b = os.path.basename(k[1])
        return ("%s (%s)" % (b, card_lbl.get(k, "job %d" % k[0]))) if base_counts.get(b, 0) > 1 else b

    for x in infos:
        x["name"] = _disp_name((x["job_id"], x["rel"]))
    roll = _scope_rollup(infos)
    by_label: dict[str, list[tuple[int, str]]] = {}
    disp_of: dict[str, str] = {}
    for x in infos:
        if x["state"] not in ("complete", "partial") or not x.get("has_work"):
            continue
        ck = (x["job_id"], x["rel"])
        for l in x["labels"]:
            lab = l["label"]
            disp_of[lab] = l["display"]
            lst = by_label.setdefault(lab, [])
            if ck not in lst:
                lst.append(ck)
    ordered = sorted(by_label.items(), key=lambda kv: (-len(kv[1]), disp_of[kv[0]]))
    min_cfg = db.get_setting("locate_index_min_clips", None)
    min_clips = int(min_cfg) if min_cfg not in (None, "") else (2 if len(ordered) > 6 else 1)
    max_labels = int(db.get_setting("locate_index_max_labels", 12) or 12)
    shown, tail = [], []
    for idx, (lab, clips) in enumerate(ordered):
        if idx < max_labels and (len(clips) >= min_clips or lab in V.DISPLAY_GATE):
            shown.append((lab, disp_of[lab], clips))
        else:
            tail.append((lab, disp_of[lab], clips))
    other_clips = sorted({c for _l, _d, cs in tail for c in cs})
    links = [{"label": disp, "raw_label": lab, "count": len(cs), "href": _filter_href(lab)} for lab, disp, cs in shown]
    if tail:
        links.append({"label": "other", "raw_label": "other", "count": len(other_clips), "href": None, "labels": [d for _l, d, _c in tail]})
    table_rows = []
    for lab, disp, cs in shown:
        names = [_disp_name(c) for c in cs]
        shown_names = ", ".join(names[:PDF_NAMES_CAP]) + ((" (+%d more)" % (len(names) - PDF_NAMES_CAP)) if len(names) > PDF_NAMES_CAP else "")
        table_rows.append([disp, len(cs), shown_names])
    if tail:
        names = [_disp_name(c) for c in other_clips]
        shown_names = ", ".join(names[:PDF_NAMES_CAP]) + ((" (+%d more)" % (len(names) - PDF_NAMES_CAP)) if len(names) > PDF_NAMES_CAP else "")
        table_rows.append(["other (%s)" % ", ".join(d for _l, d, _c in tail[:8]), len(other_clips), shown_names])
    return {
        "project_id": int(proj["id"]),
        "project": proj["name"],
        "video_clips": roll["video_clips"],
        "analyzed_clips": roll["analyzed_clips"],
        "complete_clips": roll["complete_clips"],
        "coverage_pct": roll["avg_pct"],
        "state": roll["state"],
        "banner": roll["banner"],
        "wording_line": roll["wording_line"],
        "wording": WORDING,
        "counts": [{"label": disp, "raw_label": lab, "clips": len(cs), "href": _filter_href(lab), "clip_names": [_disp_name(c) for c in cs]} for lab, disp, cs in shown],
        "other": {"clips": len(other_clips), "labels": [d for _l, d, _c in tail], "clip_names": [_disp_name(c) for c in other_clips]} if tail else None,
        "links": links,
        "table_rows": table_rows,
        "flags": {
            "clapperboard_found": len(roll["slate_clips"]),
            "clapperboard_clips": roll["slate_clips"],
            "possible_color_chart": len(roll["chart_clips"]),
            "possible_color_chart_clips": roll["chart_clips"],
            "kv": _flags_kv(roll),
        },
        "infos": infos,
        "roll": roll,
    }


def project_sections(project_id: int) -> list[dict]:
    """Sections appended to reports._project_doc(project_id): the Project object index + Flags + coverage."""
    d = _index_data(int(project_id))
    roll = d["roll"]
    if not roll["video_clips"]:
        return []
    if roll["state"] == "not_analyzed":
        return [{"h": "Object index", "paras": ["Objects: not analyzed yet.", roll["wording_line"]]}]
    paras = []
    if roll["banner"]:
        paras.append(roll["banner"])
    paras.append(roll["wording_line"])
    if not d["links"]:
        paras.append("No objects found in the analyzed frames.")
    sec = {"h": "Object index", "paras": paras, "kv": d["flags"]["kv"]}
    if d["links"]:
        sec["links"] = d["links"]
        sec["table"] = {"cols": ["Object", "Clips", "Clip names"], "rows": d["table_rows"]}
    return [sec]


def _standalone_index_html(d: dict) -> str:
    e = html.escape
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>Object index - %s</title>" % e(d["project"]),
        "<style>body{font:14px/1.45 system-ui,-apple-system,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#1c1e22;background:#f6f5f2}"
        "h1{margin:0 0 4px}h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:#5f636c;margin:22px 0 8px}"
        ".ban{border-left:3px solid #b7791f;background:#fff8eb;padding:8px 12px;margin:10px 0}"
        "table{border-collapse:collapse;width:100%%;background:#fff;border:1px solid #e5e3de;font-size:13px}"
        "th,td{padding:6px 10px;border-bottom:1px solid #e5e3de;text-align:left;vertical-align:top}th{color:#5f636c}"
        "dl{display:grid;grid-template-columns:220px 1fr;background:#fff;border:1px solid #e5e3de;margin:0}dt,dd{margin:0;padding:6px 10px;border-bottom:1px solid #e5e3de}dt{color:#5f636c}"
        ".muted{color:#5f636c;font-size:12.5px}a{color:#1d4ed8;text-decoration:none}a:hover{text-decoration:underline}</style></head><body>",
        "<h1>Object index · %s</h1>" % e(d["project"]),
    ]
    if d["state"] == "empty":
        parts.append("<p class='muted'>%s</p>" % e(d["wording_line"]))
    elif d["state"] == "not_analyzed":
        parts.append("<p class='ban'>Objects: not analyzed yet.</p>")
        parts.append("<p class='muted'>%s</p>" % e(d["wording_line"]))
    else:
        if d["banner"]:
            parts.append("<p class='ban'>%s</p>" % e(d["banner"]))
        parts.append("<p class='muted'>%s</p>" % e(d["wording_line"]))
        if d["links"]:
            lks = []
            for lk in d["links"]:
                txt = "%s %s" % (e(str(lk["label"])), e(str(lk["count"])))
                lks.append(("<a href='%s'>%s</a>" % (e(str(lk["href"]), quote=True), txt)) if lk.get("href") else txt)
            parts.append("<p><b>Clips with:</b> " + " · ".join(lks) + "</p>")
            parts.append("<h2>Clips per object</h2><table><tr><th>Object</th><th>Clips</th><th>Clip names</th></tr>"
                         + "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (e(str(r[0])), e(str(r[1])), e(str(r[2]))) for r in d["table_rows"])
                         + "</table>")
        else:
            parts.append("<p>No objects found in the analyzed frames.</p>")
        if d["flags"]["kv"]:
            parts.append("<h2>Slate and color chart flags</h2><dl>"
                         + "".join("<dt>%s</dt><dd>%s</dd>" % (e(str(k)), e(str(v))) for k, v in d["flags"]["kv"])
                         + "</dl>")
    parts.append("</body></html>")
    return "".join(parts)


def _default_project_row():
    from . import visible
    dead = visible.deleted_project_ids()
    ap = db.get_setting("active_project_id")
    if ap not in (None, ""):
        try:
            r = db.one("SELECT id FROM project WHERE id=? AND (status IS NULL OR status!='deleted')", (int(ap),))
            if r and r["id"] not in dead:
                return r
        except (TypeError, ValueError):
            pass
    for r in db.q("SELECT id FROM project WHERE status IS NULL OR status!='deleted' ORDER BY id DESC"):
        if r["id"] not in dead:
            return r
    return None


def project_index(project_id: int | None = None) -> dict:
    """Structured project object index + standalone HTML string for `locate.index`, `GET /api/locate/index` and `bin/dit-locate report`."""
    if project_id in (None, ""):
        row = _default_project_row()
        if not row:
            raise ValueError("no project yet: create a project first, or pass project=<id>")
        project_id = row["id"]
    d = _index_data(int(project_id))
    return {
        "project_id": d["project_id"],
        "project": d["project"],
        "state": d["state"],
        "video_clips": d["video_clips"],
        "analyzed_clips": d["analyzed_clips"],
        "complete_clips": d["complete_clips"],
        "coverage_pct": d["coverage_pct"],
        "banner": d["banner"],
        "wording_line": d["wording_line"],
        "wording": d["wording"],
        "counts": d["counts"],
        "other": d["other"],
        "flags": {
            "clapperboard_found": d["flags"]["clapperboard_found"],
            "clapperboard_clips": d["flags"]["clapperboard_clips"],
            "possible_color_chart": d["flags"]["possible_color_chart"],
            "possible_color_chart_clips": d["flags"]["possible_color_chart_clips"],
        },
        "html": _standalone_index_html(d),
    }


def _do_job_refresh(job_id: int) -> int:
    from . import reports, reports2
    jid = int(job_id)
    j = db.one("SELECT id, project_id, day_id FROM job WHERE id=?", (jid,))
    if not j or not db.one("SELECT 1 FROM project WHERE id=?", (j["project_id"],)) or not db.one("SELECT 1 FROM shoot_day WHERE id=?", (j["day_id"],)):
        return 0
    before = (db.one("SELECT COUNT(*) n FROM report WHERE ref=? OR ref LIKE ?", ("job%d" % jid, "job%d-%%" % jid)) or {}).get("n") or 0
    reports.build_job_reports(jid)
    reports2.build_for_job(jid, preset=db.get_setting("report_preset", "Auto per card"))
    after = (db.one("SELECT COUNT(*) n FROM report WHERE ref=? OR ref LIKE ?", ("job%d" % jid, "job%d-%%" % jid)) or {}).get("n") or 0
    return max(0, after - before)


def maybe_auto_refresh(job_id: int) -> str | None:
    """Automatic refresh from the locate engine (spec 7): at most twice per job ('head' when every video clip of the job finished S1+S2,
    and 'full' when every video clip reached 100% coverage), only when `locate_report_refresh` is on and the job already has a report."""
    if not bool(db.get_setting("locate_report_refresh", True)):
        return None
    jid = int(job_id)
    if not db.one("SELECT 1 FROM report WHERE ref=? OR ref LIKE ? LIMIT 1", ("job%d" % jid, "job%d-%%" % jid)):
        return None
    rels = locate.clip_identities(jid)
    if not rels:
        return None
    showns = [S.shown_run(jid, r) for r in rels]
    if any(sh is None or sh[1]["failed"] for sh in showns):
        return None
    all_head = all(sh[1]["head_done"] for sh in showns)
    all_full = all(sh[1]["complete"] and not sh[0].get("quick") for sh in showns)
    if not all_head and not all_full:
        return None
    done_map = dict(db.get_setting("locate_report_refreshed", {}) or {})
    done = list(done_map.get(str(jid)) or [])
    if len(done) >= 2:
        return None
    phase = None
    if all_full and "full" not in done:
        for p in ("head", "full"):
            if p not in done:
                done.append(p)
        phase = "full"
    elif all_head and "head" not in done:
        done.append("head")
        phase = "head"
    if not phase:
        return None
    _do_job_refresh(jid)
    done_map[str(jid)] = done[:2]
    db.set_setting("locate_report_refreshed", done_map)
    return phase


def refresh_reports(job_id=None, day_id=None, project_id=None) -> dict:
    """Manual 'Refresh with objects' action: rebuilds card + preset reports for the scope (and day / project reports when asked)."""
    from . import reports
    jids = []
    if job_id not in (None, ""):
        jid = int(job_id)
        if not db.one("SELECT 1 FROM job WHERE id=?", (jid,)):
            raise ValueError("no such job: %s. Pick an offloaded card first" % job_id)
        jids = [jid]
    elif day_id not in (None, ""):
        did = int(day_id)
        if not db.one("SELECT 1 FROM shoot_day WHERE id=?", (did,)):
            raise ValueError("no such shooting day: %s" % day_id)
        jids = [r["id"] for r in db.q("SELECT id FROM job WHERE day_id=? ORDER BY id", (did,))]
    elif project_id not in (None, ""):
        pid = int(project_id)
        if not db.one("SELECT 1 FROM project WHERE id=?", (pid,)):
            raise ValueError("no such project: %s" % project_id)
        jids = [r["id"] for r in db.q("SELECT id FROM job WHERE project_id=? ORDER BY id", (pid,))]
    else:
        row = _default_project_row()
        if not row:
            return {"ok": True, "jobs": [], "files_written": 0, "note": "No project yet: offload a card first."}
        project_id = row["id"]
        jids = [r["id"] for r in db.q("SELECT id FROM job WHERE project_id=? ORDER BY id", (int(project_id),))]
    files_made = 0
    for jid in jids:
        files_made += _do_job_refresh(jid)
    if day_id not in (None, ""):
        d = db.one("SELECT id, project_id FROM shoot_day WHERE id=?", (int(day_id),))
        if d and db.one("SELECT 1 FROM project WHERE id=?", (d["project_id"],)):
            before = (db.one("SELECT COUNT(*) n FROM report WHERE level='day' AND ref=?", ("day%d" % int(day_id),)) or {}).get("n") or 0
            reports.build_day_reports(int(day_id))
            after = (db.one("SELECT COUNT(*) n FROM report WHERE level='day' AND ref=?", ("day%d" % int(day_id),)) or {}).get("n") or 0
            files_made += max(0, after - before)
    if project_id not in (None, ""):
        pid = int(project_id)
        if db.one("SELECT 1 FROM project WHERE id=?", (pid,)):
            for drow in db.q("SELECT id FROM shoot_day WHERE project_id=? ORDER BY id", (pid,)):
                did = drow["id"]
                if db.one("SELECT 1 FROM report WHERE level='day' AND ref=? LIMIT 1", ("day%d" % did,)):
                    before = (db.one("SELECT COUNT(*) n FROM report WHERE level='day' AND ref=?", ("day%d" % did,)) or {}).get("n") or 0
                    reports.build_day_reports(did)
                    after = (db.one("SELECT COUNT(*) n FROM report WHERE level='day' AND ref=?", ("day%d" % did,)) or {}).get("n") or 0
                    files_made += max(0, after - before)
            before = (db.one("SELECT COUNT(*) n FROM report WHERE level='project' AND ref=?", ("project%d" % pid,)) or {}).get("n") or 0
            reports.build_project_report(pid)
            after = (db.one("SELECT COUNT(*) n FROM report WHERE level='project' AND ref=?", ("project%d" % pid,)) or {}).get("n") or 0
            files_made += max(0, after - before)
    return {"ok": True, "jobs": jids, "files_written": files_made}
