"""MOCK of the project-folder service (spec v2 section 14) for the folders UI tests and screenshots, until feature/folders lands docs/FOLDERS-API.md.
install(page, mock) answers /api/foldertree/** on the page with Playwright routes; everything else (state, projects, assets) is the real server.
The validator follows spec section 10 closely enough to drive the Problems panel; the 2T5 tree is the real project's 17 folders (spec section 8).
Not a test itself (not collected by pytest). Shapes assumed (the real doc wins when it lands):
  GET  /project/<id> -> {tree, rev, started_from, legacy, legacy_example, options:{roll_reset_daily,next_day}, saved_at, populated}
  POST /preview -> {problems, warnings, notes, fixed, where, next}      POST /project/<id> {tree, expect_rev, options, apply_from_day, started_from} -> {rev} | 409 {rev, tree, options} | 422 {problems}
  POST /project/<id>/full | /legacy      GET/POST /templates, DELETE /templates/<id>      POST /job/<id>/choice {choice}"""
import copy, datetime, json, re


def N(name, kids=None, **kw):
    d = {"name": name}
    d.update(kw)
    if kids:
        d["children"] = kids
    return d


def media(folder, role):
    return N(folder, [N("{day_dir}", [N("{roll_dir}", role=role, lazy=True)], lazy=True)])


T2T5 = {"v": 1, "children": [
    N("00-ASSETs", [media("00-VIDEOs", "footage"), media("01-PHOTOs", "stills"), media("02-AUDIOs", "sound"), N("03-GRAPHICs")]),
    N("01-DOCs", [N("00-D-PROJECTs", [N("00-BRIEF"), N("01-BREAKDOWN"), N("02-LOCATION")])]),
    N("02-IMPORTs", [N("00-VIDEOs"), N("01-STILLs"), N("02-AUDIOs"), N("03-GRAPHICs")]),
    N("03-EXPORTs"),
]}
FULL = {"v": 1, "children": [
    N("00-ASSETs", [N("04-AI", [
        N("00-REFs", [N(x) for x in ("00-FACEs", "01-BODYs", "02-WARDROBEs", "03-LOCATIONs", "04-STYLEs", "05-MOTIONs", "06-VOICEs")]),
        N("01-IMG", [N("00-I-BASE", [N(x) for x in ("00-T2I", "01-I2I", "02-FSWAP", "03-IPADAPT", "04-CNET")]), N("01-I-SEL"), N("02-I-POST")]),
        N("02-VID", [N("00-V-BASE", [N(x) for x in ("00-I2V", "01-T2V", "02-V2V", "03-A2V", "04-R2V")]), N("01-V-SEL"), N("02-V-POST")]),
        N("03-AUD", [N(x) for x in ("00-VOICE", "01-MUSIC", "02-SFX", "03-STEMs")]),
        N("04-COMP", [N(x) for x in ("00-MASKs", "01-LAYERs", "02-FINALs")]),
        N("05-READY", [N(x) for x in ("00-RDY-IMGs", "01-RDY-VIDs", "02-RDY-AUDs")])])]),
    N("03-EXPORTs", [N("00-E-TO-AI", [N(x) for x in ("00-FRAMEs", "01-SEQs", "02-CLIPs", "03-PHOTOs", "04-MASKs", "05-CTRLs", "06-AUDIOs")]), N("01-E-AUDIOs"), N("02-E-PHOTOs"), N("03-E-VIDEOs")]),
]}

PER_CARD = ("day_dir", "roll_dir", "date", "cam_slug", "card", "kind", "operator", "day_nn", "month_nn", "dom", "mon", "roll_no", "clip_type", "scene", "shot", "take", "reel", "codec", "day", "camera", "roll", "bin", "volume", "source_folder")
KNOWN = set(PER_CARD) | {"project"}
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}
DIT_NAMES = {"_REPORTS", "_HANDOVER", "_REPORT", "_QUARANTINE", "_player", "_UNRESOLVED", ".DS_Store"}
KIND = {"footage": "RV", "sound": "RA", "stills": "RP"}
ROLE_NAME = {"footage": "Footage", "sound": "Sound", "stills": "Photos"}


def count_fixed(nodes, in_lazy=False):
    n = 0
    for x in nodes or []:
        lazy = in_lazy or x.get("lazy") or bool(re.search(r"\{(?!project\})[a-z_]+\}", x["name"]))
        if not lazy:
            n += 1
        n += count_fixed(x.get("children"), lazy)
    return n


def has_card_tok(name):
    return bool(re.search(r"\{(?!project\})[a-z_]+\}", name or ""))


def resolve(name, role=None, day=(1, 10, 15, "OCT"), cam="BMD6K", roll=1, project="PROJ"):
    kind = KIND.get(role or "footage", "RV")
    d = {"project": project, "day_dir": "D%02d-%02d-%02d%s" % day, "roll_dir": "D%02d-%s-%s-R%02d" % (day[0], kind, cam, roll), "date": "2026-10-%02d" % day[2], "cam_slug": cam, "card": "A001", "kind": kind,
         "operator": "Ayse", "day_nn": "%02d" % day[0], "month_nn": "%02d" % day[1], "dom": "%02d" % day[2], "mon": day[3], "roll_no": "%02d" % roll, "clip_type": "VIDEO", "scene": "no-scene", "shot": "no-shot",
         "take": "no-take", "reel": "no-reel", "codec": "BRAW", "day": "D%02d" % day[0], "camera": "Cam A", "roll": "R%02d" % roll, "bin": "A001", "volume": "EOS_DIGITAL", "source_folder": "CLIP"}
    return re.sub(r"\{([a-z_]+)\}", lambda m: d.get(m.group(1), m.group(0)), name)


def validate(tree, project="PROJ"):
    probs, warns, notes = [], [], []
    roles = {}

    def walk(nodes, path, depth, lazy_above):
        seen = {}
        for i, n in enumerate(nodes):
            p = path + [i]
            nm = n["name"]
            if not nm.strip():
                probs.append({"path": p, "msg": "Give the folder a name."})
            else:
                low = nm.lower()
                if re.search(r'[/\\:*?"<>|]', nm) or any(ord(c) < 32 for c in nm):
                    probs.append({"path": p, "msg": 'A folder name cannot contain / \\ : * ? " < > |.'})
                elif nm in (".", "..") or nm[0] in ". " or nm[-1] in ". ":
                    probs.append({"path": p, "msg": "A folder name cannot start or end with a dot or a space."})
                elif nm.split(".")[0].upper() in RESERVED:
                    probs.append({"path": p, "msg": "%s is a reserved name on some drives. Use another." % nm})
                elif depth == 1 and nm in DIT_NAMES:
                    probs.append({"path": p, "msg": "%s is used by DIT+. Use another." % nm})
                elif len(nm) > 64:
                    probs.append({"path": p, "msg": "Too long: 64 characters at most."})
                else:
                    for t in re.findall(r"\{([^{}]*)\}", nm):
                        if t not in KNOWN:
                            probs.append({"path": p, "msg": "Unknown piece {%s}. Pick one from the list." % t})
                    if nm.count("{") != nm.count("}"):
                        probs.append({"path": p, "msg": "Unclosed { in the name. Close the piece with }."})
                if low in seen:
                    probs.append({"path": p, "msg": "Two folders here are called %s. Names are not case sensitive on the drives." % nm})
                seen[low] = i
            if depth > 12:
                probs.append({"path": p, "msg": "Too deep: 12 levels at most."})
            r = n.get("role")
            if r:
                roles.setdefault(r, []).append(p)
                if n.get("children"):
                    probs.append({"path": p, "msg": "A folder that holds %s cannot have subfolders." % ROLE_NAME[r]})
            walk(n.get("children") or [], p, depth + 1, lazy_above or n.get("lazy"))
    walk(tree["children"], [], 1, False)
    for r, ps in roles.items():
        if len(ps) > 1:
            for p in ps[1:]:
                probs.append({"path": p, "msg": "Only one folder can hold %s." % ROLE_NAME[r]})
    if "footage" not in roles:
        probs.append({"path": [], "msg": "Mark one folder for camera footage."})
    else:
        names, node, ch = [], None, tree["children"]
        for i in roles["footage"][0]:
            node = ch[i]
            names.append(resolve(node["name"], node.get("role"), project=project))
            ch = node.get("children") or []
        full = "/".join([project] + names)
        if len(full) > 180:
            probs.append({"path": roles["footage"][0], "msg": "The path is %d characters; 180 is the limit. Shorten a name." % len(full)})
        if not any(has_card_tok(x) and any(t in x for t in ("{roll_dir}", "{roll_no}", "{card}", "{volume}")) for x in [n for n in _names(tree, roles["footage"][0])]):
            warns.append({"path": roles["footage"][0], "msg": "Two cards would share this folder. The second one becomes %s-2." % names[-1]})
        elif not any(any(t in x for t in ("{cam_slug}", "{roll_dir}")) for x in _names(tree, roles["footage"][0])):
            warns.append({"path": roles["footage"][0], "msg": "No camera in the path. Cards from different cameras would mix."})
    if "sound" not in roles:
        notes.append({"path": [], "msg": "No Sound folder: recorder cards go into the Footage folder."})
    if any(("{scene}" in n or "{reel}" in n) for n in _all_names(tree["children"])):
        warns.append({"path": [], "msg": "Scene and Reel print no-scene on most cards."})
    return probs, warns, notes, roles


def _names(tree, path):
    out, ch = [], tree["children"]
    for i in path:
        out.append(ch[i]["name"])
        ch = ch[i].get("children") or []
    return out


def _all_names(nodes):
    for n in nodes:
        yield n["name"]
        yield from _all_names(n.get("children") or [])


def fixed_paths(tree, project):
    out = [project]

    def rec(nodes, path, in_lazy):
        for n in nodes:
            lazy = in_lazy or n.get("lazy") or has_card_tok(n["name"])
            if not lazy:
                out.append("/".join(path + [n["name"]]))
            rec(n.get("children") or [], path + [n["name"]], lazy)
    rec(tree["children"], [project], False)
    return out


def merge(dst, src):
    """add the fragment's folders to the tree by name (case-insensitive), keeping what is there"""
    for s in src:
        hit = next((d for d in dst if d["name"].lower() == s["name"].lower()), None)
        if hit is None:
            dst.append(copy.deepcopy(s))
        elif s.get("children"):
            hit.setdefault("children", [])
            merge(hit["children"], s["children"])


class Mock:
    def __init__(self, pid, name="2026-11-AVSYNC", legacy_pid=None, legacy_name="2026-11-LEGACY"):
        now = (datetime.datetime.utcnow() - datetime.timedelta(minutes=12)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.names = {str(pid): name}
        self.p = {str(pid): {"tree": copy.deepcopy(T2T5), "rev": 3, "started": "2T5", "opts": {"roll_reset_daily": False}, "legacy": False, "saved_at": now,
                             "populated": {"00-ASSETs/00-VIDEOs": 4}}}
        if legacy_pid is not None:
            self.names[str(legacy_pid)] = legacy_name
            self.p[str(legacy_pid)] = {"tree": {"v": 1, "children": [N("{day}_{date}", [N("{camera}_{operator}", [N("{roll}", role="footage", lazy=True)], lazy=True)], lazy=True)]},
                                       "rev": 1, "started": "", "opts": {"roll_reset_daily": False}, "legacy": True, "saved_at": now, "populated": {}, "next_day": 3}
        self.templates = [{"id": "t-2t5", "name": "2T5", "builtin": True, "tree": copy.deepcopy(T2T5)},
                          {"id": "t-2t5-full", "name": "2T5-FULL", "builtin": True, "fragment": True, "tree": copy.deepcopy(FULL)},
                          {"id": "t-doc", "name": "Documentary", "builtin": False, "tree": {"v": 1, "children": [N("00-RUSHES", [media("00-CAMs", "footage"), media("01-SOUNDs", "sound")]), N("01-NOTES")]}}]
        self.calls = []
        self.conflict_next = None       # a dict {tree, opts} the next save answers 409 with
        self.fail_preview = False
        self.choices = {}
        self.hist = {}

    # --- the answers ---
    def get_project(self, pid):
        s = self.p.get(str(pid))
        if not s:
            return 404, {"error": "No folder structure for this project."}
        name = self.names[str(pid)]
        out = {"tree": s["tree"], "rev": s["rev"], "started_from": s["started"], "legacy": s["legacy"], "options": dict(s["opts"], next_day=s.get("next_day", 1)), "saved_at": s["saved_at"], "populated": s["populated"]}
        if s["legacy"]:
            out["legacy_example"] = "%s/D03_2026-11-09/CamA_Ayse/A001" % name
        return 200, out

    def preview(self, body):
        if self.fail_preview:
            return 500, {"error": "The folder service is busy."}
        tree = body["tree"]
        name = self.names.get(str(body.get("project_id")), "PROJ")
        probs, warns, notes, roles = validate(tree, name)
        v = {"problems": probs, "warnings": warns, "notes": notes, "fixed": fixed_paths(tree, name), "where": [], "next": []}
        if "footage" in roles:
            names, ch, nodes = [], tree["children"], []
            for i in roles["footage"][0]:
                nodes.append(ch[i])
                ch = ch[i].get("children") or []
            path = "/".join([name] + [resolve(n["name"], n.get("role"), project=name) for n in nodes])
            v["where"] = [{"label": "Backup A", "path": path}, {"label": "Backup B", "path": path}, {"label": "Drive copy", "path": path}]
            p2 = "/".join([name] + [resolve(n["name"], n.get("role"), day=(2, 10, 16, "OCT"), cam="FX3", roll=1, project=name) for n in nodes])
            v["next"] = [{"label": "Backup A", "path": p2}]
        return 200, v

    def save(self, pid, body):
        s = self.p[str(pid)]
        if self.conflict_next is not None:
            c, self.conflict_next = self.conflict_next, None
            s["tree"] = c["tree"]; s["rev"] += 1; s["opts"] = c.get("opts", s["opts"]); s["legacy"] = False
            return 409, {"error": "changed", "rev": s["rev"], "tree": s["tree"], "options": s["opts"]}
        if body.get("expect_rev") != s["rev"]:
            return 409, {"error": "changed", "rev": s["rev"], "tree": s["tree"], "options": s["opts"]}
        probs, warns, notes, roles = validate(body["tree"], self.names[str(pid)])
        if probs:
            return 422, {"error": "The structure has problems.", "problems": probs}
        self.hist.setdefault(str(pid), []).append((s["rev"], copy.deepcopy(s["tree"]), copy.deepcopy(s["opts"])))
        s["tree"] = body["tree"]; s["rev"] += 1; s["opts"] = body.get("options", s["opts"]); s["legacy"] = False; s["started"] = body.get("started_from") or s["started"] or ""
        s["saved_at"] = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return 200, {"rev": s["rev"]}

    def full(self, pid):
        s = self.p[str(pid)]
        merge(s["tree"]["children"], FULL["children"])
        s["rev"] += 1
        return 200, {"rev": s["rev"], "tree": s["tree"]}

    def legacy(self, pid):
        s = self.p[str(pid)]
        s["legacy"] = True; s["rev"] += 1
        return 200, {"legacy": True, "rev": s["rev"]}

    def handle(self, method, path, body):
        self.calls.append((method, path, body))
        m = re.match(r"^/project/(\d+)(/full|/legacy)?$", path)
        if m:
            pid, sub = m.group(1), m.group(2)
            if method == "GET":
                return self.get_project(pid)
            if pid not in self.p:
                return 404, {"error": "No folder structure for this project."}
            if sub == "/full":
                return self.full(pid)
            if sub == "/legacy":
                return self.legacy(pid)
            return self.save(pid, body)
        if path == "/preview" and method == "POST":
            return self.preview(body)
        if path == "/templates":
            if method == "GET":
                return 200, {"templates": self.templates}
            nm = (body.get("name") or "").strip()
            if not (1 <= len(nm) <= 40):
                return 422, {"error": "Names are 1 to 40 characters."}
            if nm.lower() == "2t5":
                return 422, {"error": "2T5 is the built-in name. Use another."}
            t = {"id": "t-%d" % (len(self.templates) + 1), "name": nm, "builtin": False, "tree": body["tree"]}
            self.templates.append(t)
            return 200, {"id": t["id"]}
        m = re.match(r"^/templates/([\w-]+)$", path)
        if m and method == "DELETE":
            self.templates = [t for t in self.templates if t["id"] != m.group(1)]
            return 200, {"ok": True}
        m = re.match(r"^/job/(\d+)/choice$", path)
        if m and method == "POST":
            self.choices[m.group(1)] = body.get("choice")
            return 200, {"ok": True}
        return 404, {"error": "not found"}


def install(pg, mock):
    def h(route):
        req = route.request
        path = req.url.split("/api/foldertree", 1)[1].split("?", 1)[0]
        body = json.loads(req.post_data) if req.post_data else None
        code, j = mock.handle(req.method, path, body)
        route.fulfill(status=code, content_type="application/json", body=json.dumps(j))
    pg.route("**/api/foldertree/**", h)


def mk_card(job, name="EOS_DIGITAL", state="one_copy", info=True, fail=None, serial="0123456789AB", kind="reader"):
    c = {"type": "card", "key": "card-J%d" % job, "name": name, "job_id": job, "camera": "Cam A", "card_label": "A00%d" % job, "roll": "R0%d" % job, "operator": "Ayse", "camera_model": "Sony FX6",
         "camera_code": "", "family": "XDCAM", "state": state, "label": "One copy only" if state == "one_copy" else "Verified", "reason": "Backup B could not create its folders.", "safe": state == "done",
         "unsafe": state != "done", "files": 24, "bytes": 32000000000, "identity": "resolved", "mount": "/Volumes/" + name, "read_only": True, "serial": serial, "capacity": 512000000000, "alerts": [], "copies": []}
    if info:
        c["card_info"] = {"name": name, "brand": "Canon", "model": "CFexpress Type B 512GB", "serial": serial, "serial_kind": kind if serial else "none",
                          "uuid": "4C1B7E2A-9F10-4B6B-8E0A-5D7F2C9A31E0", "capacity": 512000000000, "fs": "exFAT"}
    if fail:
        c["tree_fail"] = fail
    return c


def card_overlay(pg, cards, extra=None):
    """put mocked offload cards (with card_info / tree_fail) at the front of /api/state; the real server answers the rest"""
    def h(route):
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"})
        j = r.json()
        j["cards"] = [copy.deepcopy(c) for c in cards()] + [c for c in j.get("cards", []) if c.get("type") != "card"]
        j.setdefault("settings", {})["default_folder_template"] = "2T5"          # the signal that the folder service is on (ui/folders.js available())
        if extra:
            extra(j)
        route.fulfill(response=r, json=j)
    pg.route("**/api/state", h)
