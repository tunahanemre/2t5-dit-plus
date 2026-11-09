"""MOCK of the project-folder service for the folders UI tests and screenshots. It follows docs/FOLDERS-API.md of feature/folders (read 2026-11-09 from the backend worktree, not yet committed
there): tree {v:1,nodes:[{id,name,role,lazy,children}]}, preview {problems:[{node,msg}],warnings,notes,fixed,examples,next,pieces}, save -> {ok,rev,diff}, 409 {error,...state}, Create full tree
{preview:true} -> {count}, delete a template with POST .../delete, job.role_choice + POST /api/job/<id>/choose, card_info / card_line.
install(page, mock) answers /api/foldertree/** and /api/job/*/choose on the page with Playwright routes; everything else (state, projects, assets) is the real server.
The validator follows spec section 10 closely enough to drive the Problems panel; the 2T5 tree is the real project's 17 folders (spec section 8). Not a test itself (not collected by pytest)."""
import copy, datetime, itertools, json, re

_ids = itertools.count(1)


def N(name, kids=None, role=None, lazy=False):
    return {"id": "m%06x" % next(_ids), "name": name, "role": role, "lazy": lazy, "children": kids or []}


def media(folder, role):
    return N(folder, [N("{day_dir}", [N("{roll_dir}", role=role, lazy=True)], lazy=True)])


def t2t5():
    return {"v": 1, "nodes": [
        N("00-ASSETs", [media("00-VIDEOs", "footage"), media("01-PHOTOs", "stills"), media("02-AUDIOs", "sound"), N("03-GRAPHICs")]),
        N("01-DOCs", [N("00-D-PROJECTs", [N("00-BRIEF"), N("01-BREAKDOWN"), N("02-LOCATION")])]),
        N("02-IMPORTs", [N("00-VIDEOs"), N("01-STILLs"), N("02-AUDIOs"), N("03-GRAPHICs")]),
        N("03-EXPORTs"),
    ]}


def full_fragment():
    return {"v": 1, "nodes": [
        N("00-ASSETs", [N("04-AI", [
            N("00-REFs", [N(x) for x in ("00-FACEs", "01-BODYs", "02-WARDROBEs", "03-LOCATIONs", "04-STYLEs", "05-MOTIONs", "06-VOICEs")]),
            N("01-IMG", [N("00-I-BASE", [N(x) for x in ("00-T2I", "01-I2I", "02-FSWAP", "03-IPADAPT", "04-CNET")]), N("01-I-SEL"), N("02-I-POST")]),
            N("02-VID", [N("00-V-BASE", [N(x) for x in ("00-I2V", "01-T2V", "02-V2V", "03-A2V", "04-R2V")]), N("01-V-SEL"), N("02-V-POST")]),
            N("03-AUD", [N(x) for x in ("00-VOICE", "01-MUSIC", "02-SFX", "03-STEMs")]),
            N("04-COMP", [N(x) for x in ("00-MASKs", "01-LAYERs", "02-FINALs")]),
            N("05-READY", [N(x) for x in ("00-RDY-IMGs", "01-RDY-VIDs", "02-RDY-AUDs")])])]),
        N("03-EXPORTs", [N("00-E-TO-AI", [N(x) for x in ("00-FRAMEs", "01-SEQs", "02-CLIPs", "03-PHOTOs", "04-MASKs", "05-CTRLs", "06-AUDIOs")]), N("01-E-AUDIOs"), N("02-E-PHOTOs"), N("03-E-VIDEOs")]),
    ]}


PIECES = [{"token": t, "label": l, "group": g} for t, l, g in (
    ("project", "Project (2026-10-MERZIGO)", "main"), ("day_dir", "Day folder (D01-10-15OCT)", "main"), ("roll_dir", "Roll folder (D01-RV-BMD6K-R01)", "main"), ("date", "Date (2026-10-15)", "main"),
    ("cam_slug", "Camera slug (BMD6K)", "main"), ("card", "Card (A001)", "main"), ("kind", "Kind (RV)", "main"), ("operator", "Operator (Ayse)", "main"),
    ("day_nn", "Day number (01)", "more"), ("month_nn", "Month number (10)", "more"), ("dom", "Day of month (15)", "more"), ("mon", "Month name (OCT)", "more"), ("roll_no", "Roll number (01)", "more"),
    ("clip_type", "Clip type (VIDEO)", "more"), ("scene", "Scene (no-scene)", "more"), ("shot", "Shot (no-shot)", "more"), ("take", "Take (no-take)", "more"), ("reel", "Reel (no-reel)", "more"),
    ("codec", "Codec (BRAW)", "more"), ("day", "Day (D01)", "more"), ("camera", "Camera (CamA)", "more"), ("roll", "Roll (A001)", "more"), ("bin", "Bin (A001)", "more"), ("volume", "Volume (EOS_DIGITAL)", "more"),
    ("source_folder", "Source folder (CLIP)", "more"))]
PER_CARD = {"day_dir", "roll_dir", "date", "cam_slug", "card", "kind", "operator", "day_nn", "month_nn", "dom", "mon", "roll_no", "clip_type", "scene", "shot", "take", "reel", "codec", "day", "camera", "roll", "bin", "volume", "source_folder"}
KNOWN = PER_CARD | {"project"}
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {"COM%d" % i for i in range(1, 10)} | {"LPT%d" % i for i in range(1, 10)}
DIT_NAMES = {"_REPORTS", "_HANDOVER", "_REPORT", "_QUARANTINE", "_player", "_UNRESOLVED", ".DS_Store"}
KIND = {"footage": "RV", "sound": "RA", "stills": "RP"}
ROLE_WORD = {"footage": "camera footage", "sound": "sound", "stills": "photos"}


def pieces_of(name):
    return re.findall(r"\{([^{}]*)\}", name or "")


def is_card(name):
    return any(p != "project" for p in pieces_of(name))


def count_fixed(nodes, in_lazy=False):
    n = 0
    for x in nodes or []:
        lazy = in_lazy or x.get("lazy") or is_card(x["name"])
        if not lazy:
            n += 1
        n += count_fixed(x.get("children"), lazy)
    return n


def walk(nodes, chain=()):
    for n in nodes:
        c = chain + (n,)
        yield n, c
        yield from walk(n.get("children") or [], c)


def ctx(project, day=(1, 10, 15, "OCT"), cam="BMD6K", roll=1, kind="RV"):
    d = {"project": project, "day_dir": "D%02d-%02d-%02d%s" % day, "roll_dir": "D%02d-%s-%s-R%02d" % (day[0], kind, cam, roll), "date": "2026-10-%02d" % day[2], "cam_slug": cam, "card": "A001", "kind": kind,
         "operator": "Ayse", "day_nn": "%02d" % day[0], "month_nn": "%02d" % day[1], "dom": "%02d" % day[2], "mon": day[3], "roll_no": "%02d" % roll, "clip_type": "VIDEO", "scene": "no-scene", "shot": "no-shot",
         "take": "no-take", "reel": "no-reel", "codec": "BRAW", "day": "D%02d" % day[0], "camera": "CamA", "roll": "A001", "bin": "A001", "volume": "EOS_DIGITAL", "source_folder": "CLIP"}
    return d


def resolve(name, c):
    miss = []
    def sub(m):
        t = m.group(1)
        if t in ("scene", "shot", "take", "reel"):
            miss.append(t)
        return c.get(t, m.group(0))
    return re.sub(r"\{([a-z_]+)\}", sub, name), miss


def validate(tree, project="PROJ"):
    probs, warns, notes = [], [], []
    roles = {}
    nodes = tree["nodes"]

    def level(ns, depth):
        seen = {}
        for n in ns:
            nm = n["name"]
            low = nm.lower()
            if not nm.strip():
                probs.append({"node": n["id"], "msg": "Give the folder a name."})
            elif re.search(r'[/\\:*?"<>|]', nm) or any(ord(c) < 32 for c in nm):
                probs.append({"node": n["id"], "msg": 'A folder name cannot contain / \\ : * ? " < > |.'})
            elif nm in (".", "..") or nm[0] in ". " or nm[-1] in ". ":
                probs.append({"node": n["id"], "msg": "A folder name cannot start or end with a dot or a space."})
            elif nm.split(".")[0].upper() in RESERVED:
                probs.append({"node": n["id"], "msg": "%s is a reserved name on some drives. Use another." % nm})
            elif depth == 1 and nm in DIT_NAMES:
                probs.append({"node": n["id"], "msg": "%s is used by DIT+. Use another." % nm})
            elif len(nm) > 64:
                probs.append({"node": n["id"], "msg": "Too long: 64 characters at most."})
            else:
                for t in pieces_of(nm):
                    if t not in KNOWN:
                        probs.append({"node": n["id"], "msg": "Unknown piece {%s}. Pick one from the list." % t})
                if nm.count("{") != nm.count("}"):
                    probs.append({"node": n["id"], "msg": "Unclosed { in the name. Close the piece with }."})
            if low in seen:
                probs.append({"node": n["id"], "msg": "Two folders here are called %s. Names are not case sensitive on the drives." % nm})
            seen[low] = 1
            if depth > 12:
                probs.append({"node": n["id"], "msg": "Too deep: 12 levels at most."})
            if n.get("role"):
                roles.setdefault(n["role"], []).append(n)
                if n.get("children"):
                    probs.append({"node": n["id"], "msg": "This folder holds the cards' own folders, so it cannot have subfolders."})
                if not any(p in PER_CARD for p in pieces_of(nm)):
                    probs.append({"node": n["id"], "msg": "This folder's name must change per card. Add the Roll folder piece."})
            level(n.get("children") or [], depth + 1)
    level(nodes, 1)
    if "footage" not in roles:
        probs.append({"node": None, "msg": "Mark one folder for camera footage."})
    for r, lst in roles.items():
        for n in lst[1:]:
            probs.append({"node": n["id"], "msg": "Only one folder can hold %s." % ROLE_WORD[r]})
    if not probs:
        for r, lst in roles.items():
            node = lst[0]
            chain = next(c for n, c in walk(nodes) if n is node)
            rel = "/".join([project] + [resolve(x["name"], ctx(project))[0] for x in chain])
            if len(rel) > 180:
                probs.append({"node": node["id"], "msg": "The path is %d characters; 180 is the limit. Shorten a name." % len(rel)})
            elif not any(p in PER_CARD for x in chain for p in pieces_of(x["name"])):
                warns.append({"node": node["id"], "msg": "Two cards would share this folder. The second one becomes %s-2." % chain[-1]["name"]})
            elif r == "footage" and not any(p in ("cam_slug", "roll_dir", "camera") for x in chain for p in pieces_of(x["name"])):
                warns.append({"node": node["id"], "msg": "No camera in the path. Cards from different cameras would mix."})
        if "sound" not in roles:
            notes.append("No Sound folder: recorder cards go into the Footage folder.")
        if "stills" not in roles:
            notes.append("No Photos folder: photo cards go into the Footage folder.")
        if any(p in ("scene", "reel") for n, c in walk(nodes) for p in pieces_of(n["name"])):
            warns.append({"node": None, "msg": "Scene and Reel print no-scene on most cards."})
    return probs, warns, notes, roles


def fixed_paths(tree, project):
    out = [project]

    def rec(nodes, path, in_lazy):
        for n in nodes:
            lazy = in_lazy or n.get("lazy") or is_card(n["name"])
            if not lazy:
                out.append("/".join(path + [n["name"]]))
            rec(n.get("children") or [], path + [n["name"]], lazy)
    rec(tree["nodes"], [project], False)
    return out


def merge(dst, src):
    """add the fragment's folders to the nodes by name (case-insensitive), keeping what is there"""
    for s in src:
        hit = next((d for d in dst if d["name"].lower() == s["name"].lower()), None)
        if hit is None:
            dst.append(copy.deepcopy(s))
        elif s.get("children"):
            merge(hit["children"], s["children"])


def full_count(nodes):
    probe = copy.deepcopy(nodes)
    before = count_fixed(probe)
    merge(probe, full_fragment()["nodes"])
    return count_fixed(probe) - before


def flat(nodes, parent=None, path=()):
    out = {}
    for n in nodes:
        p = path + (n["name"],)
        out[n["id"]] = {"n": n, "parent": parent, "key": "/".join(p)}
        out.update(flat(n.get("children") or [], n["id"], p))
    return out


class Mock:
    def __init__(self, pid, name="2026-11-AVSYNC", legacy_pid=None, legacy_name="2026-11-LEGACY"):
        now = (datetime.datetime.utcnow() - datetime.timedelta(minutes=12)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.names = {str(pid): name}
        self.main = str(pid)
        self.cams = [{"id": 11, "label": "Cam A", "slug": "BMD6K", "locked": True}, {"id": 12, "label": "Cam B", "slug": None, "locked": False}]
        self.p = {str(pid): {"tree": t2t5(), "rev": 3, "started": "2T5", "roll": False, "legacy": False, "saved_at": now, "populated": {"00-ASSETs/00-VIDEOs": 4}, "conflict": [], "apply_from_day": None}}
        if legacy_pid is not None:
            self.names[str(legacy_pid)] = legacy_name
            self.p[str(legacy_pid)] = {"tree": {"v": 1, "nodes": [N("{day}_{date}", [N("{camera}_{operator}", [N("{roll}", role="footage", lazy=True)], lazy=True)], lazy=True)]},
                                       "rev": 1, "started": "", "roll": False, "legacy": True, "saved_at": now, "populated": {}, "conflict": [], "apply_from_day": 3}
        self.templates = [{"id": "t-2t5", "name": "2T5", "builtin": True, "tree": t2t5()},
                          {"id": "t-doc", "name": "Documentary", "builtin": False, "tree": {"v": 1, "nodes": [N("00-RUSHES", [media("00-CAMs", "footage"), media("01-SOUNDs", "sound")]), N("01-NOTES")]}}]
        self.calls = []
        self.conflict_next = None       # {nodes} the next save answers 409 with (somebody else saved first)
        self.fail_preview = False
        self.choices = {}

    # --- the answers ---
    def state(self, pid):
        s = self.p.get(str(pid))
        if not s:
            return 404, {"error": "No folder structure for this project."}
        name = self.names[str(pid)]
        out = {"project_id": int(pid), "project": name, "has_structure": not s["legacy"], "legacy": s["legacy"], "legacy_tpl": "{project}/{day}_{date}/{camera}_{operator}/{roll}", "legacy_example": None,
               "rev": s["rev"], "tree": None if s["legacy"] else s["tree"], "started_from": None if s["legacy"] else s["started"], "apply_from_day": s["apply_from_day"], "roll_reset_daily": s["roll"],
               "conflict": s["conflict"], "from_legacy": None, "pieces": PIECES, "cameras": self.cams if str(pid) == self.main else []}
        if s["legacy"]:
            out["from_legacy"] = {"tree": s["tree"], "lossless": True, "note": ""}
        return 200, out

    def preview(self, body):
        if self.fail_preview:
            return 500, {"error": "The folder service is busy."}
        tree = body["tree"]
        name = self.names.get(str(body.get("project_id")), "PROJ")
        probs, warns, notes, roles = validate(tree, name)
        out = {"problems": probs, "warnings": warns, "notes": notes, "count": sum(1 for _ in walk(tree["nodes"])), "fixed": fixed_paths(tree, name) if not probs else [], "examples": [], "pieces": PIECES}
        if probs:
            return 200, out
        for r, lab in (("footage", "Camera cards"), ("sound", "Sound cards"), ("stills", "Photos")):
            if r not in roles:
                continue
            chain = next(c for n, c in walk(tree["nodes"]) if n is roles[r][0])
            c = ctx(name, kind=KIND[r])
            parts, miss = [name], []
            for x in chain:
                s, m = resolve(x["name"], c)
                parts.append(s); miss += m
            out["examples"].append({"role": r, "label": lab, "path": "/".join(parts), "not_filled": miss})
        out["next"] = []
        if "footage" in roles:
            chain = next(c for n, c in walk(tree["nodes"]) if n is roles["footage"][0])
            c = ctx(name, day=(2, 10, 16, "OCT"), cam="CAMB", roll=1)
            out["next"].append({"label": "Next day, other camera", "path": "/".join([name] + [resolve(x["name"], c)[0] for x in chain])})
        return 200, out

    def diff(self, old, new):
        a, b = flat(old), flat(new)
        d = {"added": [], "renamed": [], "moved": [], "removed": [], "merges": [], "populated": {}}
        for i, x in b.items():
            o = a.get(i)
            if not o:
                d["added"].append(x["key"])
            else:
                if o["n"]["name"] != x["n"]["name"]:
                    d["renamed"].append({"from": o["key"], "to": x["key"]})
                if o["parent"] != x["parent"]:
                    d["moved"].append({"from": o["key"], "to": x["key"]})
        for i, x in a.items():
            if i not in b:
                d["removed"].append(x["key"])
        return d

    def save(self, pid, body):
        s = self.p[str(pid)]
        if self.conflict_next is not None:
            c, self.conflict_next = self.conflict_next, None
            s["tree"] = {"v": 1, "nodes": c}; s["rev"] += 1; s["legacy"] = False
            return 409, dict({"error": "The structure was changed elsewhere."}, **self.state(pid)[1])
        if body.get("expect_rev") != s["rev"]:
            return 409, dict({"error": "The structure was changed elsewhere."}, **self.state(pid)[1])
        probs, warns, notes, roles = validate(body["tree"], self.names[str(pid)])
        if probs:
            return 422, {"error": probs[0]["msg"], "problems": probs}
        d = self.diff(s["tree"]["nodes"], body["tree"]["nodes"]) if not s["legacy"] else {"added": [], "renamed": [], "moved": [], "removed": [], "merges": [], "populated": {}}
        for item in d["renamed"] + d["moved"]:
            if item["from"] in s["populated"]:
                d["populated"][item["from"]] = s["populated"][item["from"]]
        for k in d["removed"]:
            if k in s["populated"]:
                d["populated"][k] = s["populated"][k]
        s["tree"] = body["tree"]; s["rev"] += 1; s["legacy"] = False; s["started"] = body.get("started_from") or s["started"] or ""
        s["conflict"] = []                         # a save settles two versions
        s["roll"] = bool(body.get("roll_reset_daily")); s["apply_from_day"] = body.get("apply_from_day") or s["apply_from_day"]
        s["saved_at"] = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return 200, {"ok": True, "rev": s["rev"], "diff": d}

    def full(self, pid, body):
        s = self.p[str(pid)]
        if body.get("preview"):
            return 200, {"count": full_count(s["tree"]["nodes"])}
        n = full_count(s["tree"]["nodes"])
        merge(s["tree"]["nodes"], full_fragment()["nodes"])
        s["rev"] += 1
        return 200, {"ok": True, "rev": s["rev"], "added": n, "diff": {}}

    def legacy(self, pid):
        s = self.p[str(pid)]
        s["legacy"] = True; s["rev"] += 1
        return 200, {"ok": True, "rev": s["rev"]}

    def handle(self, method, path, body):
        self.calls.append((method, path, body))
        m = re.match(r"^/project/(\d+)(/full|/legacy)?$", path)
        if m:
            pid, sub = m.group(1), m.group(2)
            if method == "GET":
                return self.state(pid)
            if pid not in self.p:
                return 404, {"error": "No folder structure for this project."}
            if sub == "/full":
                return self.full(pid, body or {})
            if sub == "/legacy":
                return self.legacy(pid)
            return self.save(pid, body)
        if path == "/preview" and method == "POST":
            return self.preview(body)
        if path == "/templates":
            if method == "GET":
                return 200, {"templates": self.templates, "default": "2T5"}
            nm = (body.get("name") or "").strip()
            if not (1 <= len(nm) <= 40):
                return 400, {"error": "Names are 1 to 40 characters."}
            if nm.lower() == "2t5" or any(t["name"].lower() == nm.lower() for t in self.templates):
                return 400, {"error": "A template called %s exists. Use another name." % nm}
            t = {"id": "t-%d" % (len(self.templates) + 1), "name": nm, "builtin": False, "tree": body["tree"]}
            self.templates.append(t)
            return 200, {"ok": True, "id": t["id"]}
        m = re.match(r"^/templates/([\w-]+)/delete$", path)
        if m and method == "POST":
            self.templates = [t for t in self.templates if t["id"] != m.group(1)]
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

    def choose(route):
        req = route.request
        jid = req.url.split("/api/job/", 1)[1].split("/")[0]
        body = json.loads(req.post_data or "{}")
        mock.choices[jid] = body.get("action")
        mock.calls.append(("POST", "/job/%s/choose" % jid, body))
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "action": body.get("action")}))
    pg.route("**/api/job/*/choose", choose)

    def slug(route):
        req = route.request
        cid = int(req.url.split("/api/camera/", 1)[1].split("/")[0])
        body = json.loads(req.post_data or "{}")
        mock.calls.append(("POST", "/camera/%d/slug" % cid, body))
        cam = next(c for c in mock.cams if c["id"] == cid)
        v = (body.get("slug") or "").strip().upper()
        if not re.match(r"^[A-Z0-9]{1,12}$", v):
            return route.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "Use 1 to 12 letters A-Z and digits 0-9."}))
        if any(c["slug"] == v and c["id"] != cid for c in mock.cams):
            return route.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "Another camera already uses %s in folder names. Pick a different camera name." % v}))
        if cam["slug"] and cam["slug"] != v and cam["locked"] and not body.get("confirm"):
            return route.fulfill(status=400, content_type="application/json", body=json.dumps({"error": "%s has offloads. A new name starts a new folder name; old folders stay." % cam["slug"]}))
        cam["slug"] = v
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "slug": v}))
    pg.route("**/api/camera/*/slug", slug)


def role_choice(waiting=False):
    return {"failed": {"B": "that drive is read-only"}, "ok": ["A"], "waiting": waiting, "question": "Backup B could not create its folders. You can choose to copy to A now and finish B when it is fixed.",
            "actions": [{"id": "copy_now", "label": "Copy to A now"}, {"id": "wait", "label": "Wait for B"}]}


def mk_card(job, name="EOS_DIGITAL", state="one_copy", info=True, choice=None, serial="0123456789AB", kind="reader"):
    c = {"type": "card", "key": "card-J%d" % job, "name": name, "job_id": job, "camera": "Cam A", "card_label": "A00%d" % job, "roll": "R0%d" % job, "operator": "Ayse", "camera_model": "Sony FX6",
         "camera_code": "", "family": "XDCAM", "state": state, "label": {"waiting": "Waiting", "one_copy": "One copy only"}.get(state, "Verified"), "reason": "Backup B could not create its folders.", "safe": state == "done",
         "unsafe": state != "done", "files": 24, "bytes": 32000000000, "identity": "resolved", "mount": "/Volumes/" + name, "read_only": True, "serial": serial, "capacity": 512000000000, "alerts": [], "copies": [],
         "layout": {"rel": "2026-11-AVSYNC/00-ASSETs/00-VIDEOs/D01-10-15OCT/D01-RV-BMD6K-R0%d" % job, "rev": 3, "day_n": 1, "day_date": "2026-10-15", "roll_no": job, "cam_slug": "BMD6K", "kind": "RV", "clip_type": "VIDEO"}}
    if info:
        c["card_info"] = {"volume_name": name, "brand": "Canon", "model": "CFexpress Type B 512GB", "serial": serial, "serial_kind": kind if serial else "none",
                          "volume_uuid": "4C1B7E2A-9F10-4B6B-8E0A-5D7F2C9A31E0", "capacity": 512000000000, "filesystem": "exFAT"}
        mk = "Canon CFexpress Type B 512GB"
        c["card_line"] = "Card: %s · %s · %s" % (name, mk, ("Reader serial " + serial) if serial else "No serial could be read from this card or its reader.")
    c["role_choice"] = choice
    return c


def card_overlay(pg, cards, extra=None):
    """put mocked offload cards (card_info, role_choice) at the front of /api/state; the real server answers the rest"""
    def h(route):
        r = route.fetch(headers={k: v for k, v in route.request.headers.items() if k.lower() != "if-none-match"})
        j = r.json()
        j["cards"] = [copy.deepcopy(c) for c in cards()] + [c for c in j.get("cards", []) if c.get("type") != "card"]
        j.setdefault("settings", {})["default_folder_template"] = "2T5"          # the signal that the folder service is on (ui/folders.js available())
        if extra:
            extra(j)
        route.fulfill(response=r, json=j)
    pg.route("**/api/state", h)
