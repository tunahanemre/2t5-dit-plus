"""Provider-agnostic slate reading by an AI.

The user picks, per Mac (settings are never synced):
  slate_ai_provider  none | claude | gemini | openai | local        (default none: nothing is ever sent anywhere until the user chooses)
  slate_ai_mode      cli | api_key                                   (cli = the vendor's own command line tool the user is logged in to; api_key = the vendor's API with a key)
  slate_ai_model     optional; "" = a vision-capable default of the provider
  slate_ai_base_url  only for provider "local": an OpenAI-compatible server on this Mac or LAN (Ollama, LM Studio ...)
Keys live ONLY in the macOS Keychain (service "2T5 DIT+ slate AI", account = provider). They are never in the database, a sync, a log, a report or an answer of this API.

What is sent: a few frames of the unreadable slate (small JPEGs), the board crop, what the OCR half-read, and the scene / shot / take of the neighbouring clips. NOT the project, client, card
or file names. Where it goes is `sends_to()`; the page shows it next to the setting.

Every provider is asked for the same strict JSON (per field value + certainty clear|unsure|none + a reason). The answer is judged by the same rules whatever the provider: the shape of every value is
checked here (dit/slateagent.clean_value), a 'clear' without a reason is only 'unsure', anything invalid is dropped, nothing is ever written over an existing value. The model never calls the door;
this module fills through dit/slateagent.py with the provider name as the agent (provenance "agent:claude" ...)."""
from __future__ import annotations
import base64, fcntl, io, json, logging, os, re, shutil, subprocess, threading, time, urllib.error, urllib.request
from . import config, db, slateagent

log = logging.getLogger("dit.slateai")
PROVIDERS = ("none", "claude", "gemini", "openai", "local")
MODES = ("cli", "api_key")
KEYCHAIN_SERVICE = "2T5 DIT+ slate AI"
DEFAULT_MODEL = {("claude", "cli"): "sonnet", ("claude", "api_key"): "claude-sonnet-4-5", ("gemini", "cli"): "gemini-2.5-flash", ("gemini", "api_key"): "gemini-2.5-flash",
                 ("openai", "cli"): "", ("openai", "api_key"): "gpt-4o", ("local", "api_key"): "llava", ("local", "cli"): ""}
CLI_NAME = {"claude": "claude", "gemini": "gemini", "openai": "codex"}
CLI_ENV = {"claude": "DIT_CLAUDE", "gemini": "DIT_GEMINI", "openai": "DIT_CODEX"}
SERVICE = {"claude": "Anthropic (Claude)", "gemini": "Google (Gemini)", "openai": "OpenAI (ChatGPT / GPT)", "local": "the local model server you entered"}
API_HOST = {"claude": "api.anthropic.com", "gemini": "generativelanguage.googleapis.com", "openai": "api.openai.com"}
API_URL = {"claude": "https://api.anthropic.com/v1/messages", "openai": "https://api.openai.com/v1/chat/completions",
           "gemini": "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"}
FIELDS = slateagent.FIELDS
MAX_IMAGES = 5
TIMEOUT_S = 300
HTTP = None                       # tests: (url, headers, body_dict, timeout) -> dict
RUN_CLI = None                    # tests: (cmd, prompt, cwd, timeout) -> stdout text
KEYSTORE = None                   # tests: a dict standing in for the Keychain
_run_lock = threading.Lock()
_last = {"at": None, "result": None, "running": False}


# ---------------------------------------------------------------------------------------------------------------- settings
def cfg():
    p = db.get_setting("slate_ai_provider", "none")
    m = db.get_setting("slate_ai_mode", "cli")
    return {"provider": p if p in PROVIDERS else "none", "mode": m if m in MODES else "cli", "model": (db.get_setting("slate_ai_model", "") or "").strip(),
            "base_url": (db.get_setting("slate_ai_base_url", "") or "").strip()}


def model_of(c=None):
    c = c or cfg()
    return c["model"] or DEFAULT_MODEL.get((c["provider"], c["mode"]), "")


def sends_to(c=None):
    """Plain words for the settings hint: which service the slate frame is sent to."""
    c = c or cfg()
    p = c["provider"]
    if p == "none":
        return "Nowhere: no AI is chosen, no slate frame leaves this Mac."
    how = "through the %s command line tool you are logged in to" % CLI_NAME[p] if c["mode"] == "cli" and p in CLI_NAME else "with your API key" if p != "local" else "to the server at %s" % (c["base_url"] or "(no address yet)")
    return ("The frames of an unreadable slate (a few small images of the board, what the reader half-read, the scene / shot / take of the neighbouring clips; no project, client or file names) are sent to %s %s. "
            "Nothing is sent when every slate was read automatically." % (SERVICE[p], how)) if p != "local" else \
        "The frames of an unreadable slate are sent %s. Nothing leaves your network unless that server forwards it." % how


# ---------------------------------------------------------------------------------------------------------------- keychain
def key_get(provider):
    if KEYSTORE is not None:
        return KEYSTORE.get(provider)
    try:
        r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", provider, "-w"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


_KEYS_SEEN = {"t": 0.0, "v": {}}


def keys_set(refresh=False):
    """{provider: bool} - is a key stored in the Keychain for each provider. Asks the Keychain only whether the item EXISTS (no -w: no secret is read, no prompt),
    cached for 20 s because /api/state is polled; a save or removal clears the cache."""
    if KEYSTORE is not None:
        return {p: bool(KEYSTORE.get(p)) for p in ("claude", "gemini", "openai", "local")}
    now = time.time()
    if not refresh and _KEYS_SEEN["v"] and now - _KEYS_SEEN["t"] < 20:
        return dict(_KEYS_SEEN["v"])
    out = {}
    for p in ("claude", "gemini", "openai", "local"):
        try:
            r = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", p], capture_output=True, timeout=5)
            out[p] = r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            out[p] = False
    _KEYS_SEEN.update(t=now, v=out)
    return dict(out)


def keychain_script(provider, key):
    """The one line `security -i` reads from stdin (quoted; keys with a quote or backslash never come here)."""
    return 'add-generic-password -U -s "%s" -a "%s" -l "2T5 DIT+ slate AI (%s)" -w "%s"\n' % (KEYCHAIN_SERVICE, provider, provider, key)


def _key_set(provider, key):
    """Store (or, with an empty key, remove) the key in the login Keychain. Returns True when it is stored / gone."""
    if provider not in ("claude", "gemini", "openai", "local"):
        raise ValueError("unknown provider")
    key = (key or "").strip()
    if key and (len(key) > 400 or not re.fullmatch(r"[\x21-\x7e]+", key)):
        raise ValueError("that does not look like an API key")
    if KEYSTORE is not None:
        if key: KEYSTORE[provider] = key
        else: KEYSTORE.pop(provider, None)
        return True
    if not key:
        subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", KEYCHAIN_SERVICE, "-a", provider], capture_output=True, timeout=10)
        return key_get(provider) is None
    if len(key) > 400 or not re.fullmatch(r"[\x21-\x7e]+", key):
        raise ValueError("that does not look like an API key")
    # The key goes to `security -i` on its standard input, so it is never in a process list. Read back to be sure; only if that fails fall back to the argument form.
    if '"' not in key and "\\" not in key:
        subprocess.run(["/usr/bin/security", "-i"], input=keychain_script(provider, key), capture_output=True, text=True, timeout=10)
        if key_get(provider) == key:
            return True
    r = subprocess.run(["/usr/bin/security", "add-generic-password", "-U", "-s", KEYCHAIN_SERVICE, "-a", provider, "-l", "2T5 DIT+ slate AI (%s)" % provider, "-w", key], capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        raise ValueError("the Keychain refused the key (exit %d)" % r.returncode)
    return True


def key_set(provider, key):
    """Store (or, with an empty key, remove) the key in the login Keychain. Returns True when it is stored / gone. Clears the 'is a key stored' cache either way."""
    try:
        return _key_set(provider, key)
    finally:
        _KEYS_SEEN["t"] = 0.0


def redact(text, *secrets):
    t = str(text or "")
    for s in secrets:
        if s and len(s) > 6:
            t = t.replace(s, "***")
    return re.sub(r"(AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}|sk-ant-[0-9A-Za-z_\-]{16,})", "***", t)


# ---------------------------------------------------------------------------------------------------------------- the CLIs
def find_cli(provider):
    name = CLI_NAME.get(provider)
    if not name:
        return None
    env = os.environ.get(CLI_ENV[provider])
    if env and os.access(env, os.X_OK):
        return env
    home = os.path.expanduser("~")
    for c in (shutil.which(name), home + "/.local/bin/" + name, "/opt/homebrew/bin/" + name, "/usr/local/bin/" + name, home + "/.npm-global/bin/" + name):
        if c and os.access(c, os.X_OK):
            return c
    return None


def cli_login(provider, path):
    """-> True / False / None (unknown). Cheap local checks only: nothing is sent anywhere."""
    try:
        if provider == "claude":
            r = subprocess.run([path, "auth", "status"], capture_output=True, text=True, timeout=15)
            return bool(json.loads(r.stdout).get("loggedIn"))
        if provider == "openai":
            return subprocess.run([path, "login", "status"], capture_output=True, text=True, timeout=15).returncode == 0
        if provider == "gemini":
            return True if any(os.path.exists(os.path.expanduser(p)) for p in ("~/.gemini/oauth_creds.json", "~/.gemini/google_accounts.json")) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def status(detect=True):
    c = cfg()
    out = {"provider": c["provider"], "mode": c["mode"], "model": c["model"], "model_default": DEFAULT_MODEL.get((c["provider"], c["mode"]), ""), "base_url": c["base_url"], "sends_to": sends_to(c),
           "providers": {}, "ready": False, "why_not": None, "running": _last["running"], "last_run_at": _last["at"], "last_run": _last["result"]}
    for p in ("claude", "gemini", "openai", "local"):
        e = {"label": SERVICE[p], "key_saved": bool(key_get(p)) if (detect or p == c["provider"]) else None}
        if p in CLI_NAME:
            path = find_cli(p) if detect else None
            e.update(cli_found=bool(path), cli_logged_in=cli_login(p, path) if path else None)
        out["providers"][p] = e
    out["ready"], out["why_not"] = ready(c)
    return out


def ready(c=None):
    """-> (ok, why not). Used by the trigger too: provider chosen and what it needs is there."""
    c = c or cfg()
    p = c["provider"]
    if p == "none":
        return False, "no AI provider is chosen"
    if c["mode"] == "cli":
        if p not in CLI_NAME:
            return False, "%s has no command line tool: use an API address" % p
        if not find_cli(p):
            return False, "the %s command line tool was not found on this Mac" % CLI_NAME[p]
        return True, ""
    if p == "local":
        return (True, "") if c["base_url"].startswith(("http://", "https://")) else (False, "no server address for the local model")
    return (True, "") if key_get(p) else (False, "no %s API key is saved in the Keychain" % SERVICE[p])


def host_to_check(c=None):
    c = c or cfg()
    if c["provider"] == "claude" or (c["provider"] in API_HOST and c["mode"] == "api_key"):
        return API_HOST.get(c["provider"], "api.anthropic.com")
    return {"gemini": "generativelanguage.googleapis.com", "openai": "api.openai.com"}.get(c["provider"])        # local: None = no internet needed


# ---------------------------------------------------------------------------------------------------------------- the question
SYSTEM = ("You read clapperboards (slates) in still frames for a film production's data-wrangling software, one clip at a time. You never guess: an empty answer is always better than a wrong one, "
          "because a wrong scene or take number ends up in the editor's timeline.")

PROMPT = """Look at these images of ONE clapperboard (the first is a small stored frame, the others are larger; one may be the board straightened):
{images}
{upside}
The automatic reader could not fill: {empty}. It half-read: {ocr}.
Values on neighbouring clips of the same card (context ONLY: never copy them, never count up from them): {neigh}

For each field below decide the certainty:
  "clear"  - you can read every character plainly, in the box or on the line that carries THAT field's label on the board.
  "unsure" - you see something there but a character could be another one (4/9, 1/7, 0/6/8, 5/S, 2/Z), or you cannot tell which box it belongs to.
  "none"   - the box is blank, hidden, out of focus, cut off, or you cannot tell.
Fields: scene (labels: SCENE, SC, SAHNE, SZENE, SCENA, ESC...), shot (SHOT, PLAN, SET-UP, EINSTELLUNG; a lone "SLATE" number counts as shot only if the board has no other shot label), take (TAKE, TK, CEKIM, DUBLE, PRISE), roll (ROLL, MAG), camera (CAM, CAMERA, KAMERA).
Rules: report the value exactly as written, upper case, keeping letters and slashes (12A, 73/74, 5B, 7.2, A003). Never take production names, dates, fps, timecode, a sticker or a name for a number.
A value is never "clear" because it would be a likely continuation of the neighbours. A take letter is A to E; a take number is 1 to 40.
Only these fields are wanted: {wanted}. Say "none" for any field you do not need.

Answer with ONE JSON object and nothing else:
{{"board_visible": true, "scene": {{"value": "", "certainty": "none", "why": ""}}, "shot": {{"value": "", "certainty": "none", "why": ""}}, "take": {{"value": "", "certainty": "none", "why": ""}}, "roll": {{"value": "", "certainty": "none", "why": ""}}, "camera": {{"value": "", "certainty": "none", "why": ""}}, "note": ""}}
"why" says in a few words where on the board you saw it."""


def build_prompt(item, names):
    nb = item.get("neighbours") or {}

    def one(x):
        return "none" if not x else "%s" % (", ".join("%s %s" % (f, x[f]) for f in FIELDS if x.get(f)) or "nothing filled")
    wanted = list(item["empty_fields"]) + list(item.get("optional_fields") or [])
    return PROMPT.format(images="\n".join("  - %s (%s)" % (n, l) for n, l in names), upside="(The frames were turned upright for you.)\n" if item.get("upside_down") else "",
                         empty=", ".join(item["empty_fields"]), ocr=json.dumps(item.get("ocr_partial") or {}) + " " + json.dumps(item.get("ocr_maybe") or {}),
                         neigh="previous clip " + one(nb.get("previous")) + "; next clip " + one(nb.get("next")), wanted=", ".join(wanted))


def parse_answer(text):
    """The model's text -> {board_visible, field: {value, certainty, why}, note} or None. Accepts the per-field form and the short form {fields:{f:v}, confidence, note}."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        a = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(a, dict):
        return None
    if isinstance(a.get("fields"), dict):
        conf = str(a.get("confidence") or "unsure").lower()
        out = {"board_visible": a.get("board_visible", True), "note": a.get("note", "")}
        for f, v in a["fields"].items():
            if isinstance(v, dict):
                out[f] = v
            elif v not in (None, ""):
                out[f] = {"value": v, "certainty": conf if conf in ("clear", "unsure") else "unsure", "why": a.get("why", "") if conf == "clear" else ""}
        return out
    return a


def verdict(ans, item):
    """-> (clear {field: value}, unsure {field: value}, note). Only wanted fields; 'clear' needs a reason and a clean shape (checked again by the door rules), anything else is only 'unsure' or dropped."""
    wanted = set(item["empty_fields"]) | set(item.get("optional_fields") or [])
    clear, unsure, notes = {}, {}, []
    if not ans or ans.get("board_visible") is False:
        return clear, unsure, str((ans or {}).get("note") or "no board visible")[:300]
    for f in FIELDS:
        a = ans.get(f)
        if f not in wanted or not isinstance(a, dict):
            continue
        v, c = str(a.get("value") or "").strip().upper(), str(a.get("certainty") or "none").lower()
        if not v or c == "none":
            if a.get("why"):
                notes.append("%s: %s" % (f, str(a["why"])[:80]))
            continue
        try:
            v = slateagent.clean_value(f, v)
        except ValueError:
            notes.append("%s: %r dropped (not a valid %s)" % (f, v[:20], f))
            continue
        if c == "clear" and not str(a.get("why") or "").strip():
            c = "unsure"
        (clear if c == "clear" else unsure)[f] = v
        notes.append("%s: %s" % (f, str(a.get("why") or "")[:80]))
    return clear, unsure, "; ".join(notes + ([str(ans["note"])[:100]] if ans.get("note") else []))[:480]


# ---------------------------------------------------------------------------------------------------------------- adapters
def _cli(cmd, prompt, cwd, timeout, stdin=True):
    if RUN_CLI is not None:
        return RUN_CLI(cmd, prompt, cwd, timeout)
    r = subprocess.run(cmd, input=prompt if stdin else None, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError("%s exit %s: %s" % (os.path.basename(cmd[0]), r.returncode, redact(((r.stderr or r.stdout) or "").strip()[:240])))
    return r.stdout


def ask_cli(c, prompt, files, scratch):
    p, model = c["provider"], model_of(c)
    exe = find_cli(p)
    if not exe:
        raise RuntimeError("the %s command line tool was not found" % CLI_NAME[p])
    if p == "claude":                      # the image files are read with the single tool Read, from the scratch folder only
        cmd = [exe, "-p", "--model", model or "sonnet", "--tools", "Read", "--allowedTools", "Read(/%s/**)" % os.path.realpath(scratch), "--permission-mode", "dontAsk", "--strict-mcp-config", "--disable-slash-commands",
               "--setting-sources", "project", "--no-session-persistence", "--output-format", "json", "--append-system-prompt", SYSTEM, "--add-dir", scratch]
        out = _cli(cmd, prompt, scratch, TIMEOUT_S)
        try:
            env = json.loads(out)
            return env.get("result") if isinstance(env, dict) else out
        except ValueError:
            return out
    if p == "gemini":                      # @file in the prompt attaches the image; plan mode = read-only
        cmd = [exe, "-p", SYSTEM + "\n\n" + prompt, "--skip-trust", "--approval-mode", "plan"] + (["-m", model] if model else [])
        out = _cli(cmd, None, scratch, TIMEOUT_S, stdin=False)
        return out
    if p == "openai":                      # codex exec with the images attached, read-only sandbox
        cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only"] + (["-m", model] if model else []) + sum([["-i", f] for f in files], []) + [SYSTEM + "\n\n" + prompt]
        return _cli(cmd, None, scratch, TIMEOUT_S, stdin=False)
    raise RuntimeError("no command line adapter for %s" % p)


def _post(url, headers, body, timeout=120):
    if HTTP is not None:
        return HTTP(url, headers, body, timeout)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "User-Agent": "2T5-DIT-plus/1.0", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as x:
            return json.loads(x.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError("the service answered %d: %s" % (e.code, redact(e.read().decode(errors="replace")[:200])))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError("could not reach the service: %s" % redact(e))


def ask_api(c, prompt, files):
    p, model, key = c["provider"], model_of(c), key_get(c["provider"])
    if p != "local" and not key:
        raise RuntimeError("no API key saved for %s" % p)
    imgs = [base64.b64encode(open(f, "rb").read()).decode() for f in files]
    if p == "claude":
        body = {"model": model, "max_tokens": 900, "system": SYSTEM, "messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}} for b in imgs] + [{"type": "text", "text": prompt}]}]}
        j = _post(API_URL["claude"], {"x-api-key": key, "anthropic-version": "2023-06-01"}, body)
        return "".join(x.get("text", "") for x in j.get("content", []) if isinstance(x, dict))
    if p == "gemini":
        body = {"systemInstruction": {"parts": [{"text": SYSTEM}]}, "contents": [{"role": "user", "parts": [{"inline_data": {"mime_type": "image/jpeg", "data": b}} for b in imgs] + [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}
        j = _post(API_URL["gemini"] % model, {"x-goog-api-key": key}, body)
        return "".join(pt.get("text", "") for cand in j.get("candidates", [])[:1] for pt in (cand.get("content") or {}).get("parts", []))
    base = API_URL["openai"] if p == "openai" else c["base_url"].rstrip("/") + "/chat/completions"
    body = {"model": model, "temperature": 0, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": [{"type": "text", "text": prompt}] +
            [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}} for b in imgs]}]}
    if p == "openai":
        body["response_format"] = {"type": "json_object"}
    j = _post(base, {"Authorization": "Bearer " + key} if key else {}, body)
    return ((j.get("choices") or [{}])[0].get("message") or {}).get("content", "")


def ask(c, item_or_prompt_fn, files, scratch):
    """Send the prompt + image files to the chosen provider, return the raw text. `item_or_prompt_fn(names)` -> prompt."""
    names = [(os.path.basename(f), "image %d" % (i + 1)) for i, f in enumerate(files)]
    prompt = item_or_prompt_fn(names)
    return ask_cli(c, prompt, files, scratch) if c["mode"] == "cli" else ask_api(c, prompt, files)


# ---------------------------------------------------------------------------------------------------------------- one run
def scratch_dir():
    d = os.environ.get("DIT_SLATE_AGENT_SCRATCH") or os.path.join(config.STATE_DIR, "slate-agent-scratch")
    os.makedirs(d, exist_ok=True)
    return d


def _images(item, scratch):
    """Fixed file names, overwritten on every clip: the scratch folder never grows. Frames are cut here, nothing is fetched over HTTP."""
    from . import proxy
    jid, rel = item["job_id"], item["rel"]
    out = []
    m = slateagent._row(jid, rel)
    th = (m.get("slate_read") or {}).get("thumb")
    from . import slatereader
    sp = slatereader.thumb_path(jid, th) if th else None
    if sp:
        out.append(sp)
    jobs = [("frame", f["t"]) for f in item["frames"] if f["kind"] == "frame"] + [("crop", item["frames"][0]["t"] if item["frames"] else 0.0)]
    names = [os.path.join(scratch, "slate-%d.jpg" % k) for k in range(MAX_IMAGES)]
    k = 0
    final = []
    if sp:
        with open(names[k], "wb") as f:
            f.write(open(sp, "rb").read())
        final.append(names[k]); k += 1
    for kind, t in jobs:
        if k >= MAX_IMAGES:
            break
        try:
            j = slateagent.frame_jpeg(jid, rel, t) if kind == "frame" else slateagent.crop_jpeg(jid, rel, t)
        except (KeyError, ValueError, OSError):
            continue
        with open(names[k], "wb") as f:
            f.write(j)
        final.append(names[k]); k += 1
    return final


def _log(line):
    try:
        with open(config.path("logs", "slate-agent.log"), "a") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), line))
    except OSError:
        pass


def process_clip(item, c, dry=False):
    agent, cid, name = c["provider"], item["clip_id"], item["clip_name"]
    owner = "%s@%s" % (agent, slateagent._me())
    scratch = scratch_dir()
    try:
        slateagent.claim(cid, agent, owner)
    except slateagent.Refused as e:
        return {"clip": name, "result": "not-claimed", "why": str(e)}
    files = _images(item, scratch)
    if not files:
        slateagent.skip(cid, agent, "no frame could be cut (the verified copy is not connected)", owner)
        return {"clip": name, "result": "skipped", "why": "no frame"}
    try:
        ans = parse_answer(ask(c, lambda names: build_prompt(item, names), files, scratch))
    except Exception as e:                                          # provider down, key refused, CLI logged out ...: logged without secrets, the clip stays pending for a later run
        why = redact(e, key_get(c["provider"]))
        _log("%s: %s failed: %s" % (name, agent, why))
        slateagent._release_claim(cid, owner)
        return {"clip": name, "result": "error", "why": why}
    if ans is None:
        slateagent.skip(cid, agent, "the AI gave no usable answer; not asked again for this reading", owner)
        return {"clip": name, "result": "skipped", "why": "no answer"}
    clear, unsure, note = verdict(ans, item)
    res = {"clip": name, "clear": clear, "unsure": unsure, "note": note}
    if dry:
        slateagent._release_claim(cid, owner)
        res["result"] = "dry-run"
        return res
    if clear:
        res["fill"] = slateagent.fill(cid, clear, agent, "clear", note, owner)
    if unsure:
        slateagent.claim(cid, agent, owner)
        res["suggest"] = slateagent.fill(cid, unsure, agent, "unsure", note, owner)
    if not clear and not unsure:
        slateagent.skip(cid, agent, note or "nothing readable", owner)
        res["result"] = "skipped"
    else:
        res["result"] = "filled" if clear else "suggested"
    return res


def run_once(only=None, dry=False, max_clips=8):
    """One run over the pending clips with the chosen provider. One at a time per Mac (a file lock, so a second process cannot start either). -> summary dict."""
    c = cfg()
    ok, why = ready(c)
    if not ok:
        return {"ok": False, "why": why, "results": []}
    if not slateagent.enabled():
        return {"ok": False, "why": "'Agents can fill unreadable slates' is switched off", "results": []}
    if not _run_lock.acquire(blocking=False):
        return {"ok": False, "why": "a run is already going", "results": []}
    lock = None
    try:
        lock = open(os.path.join(scratch_dir(), "run.lock"), "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"ok": False, "why": "another run holds the lock", "results": []}
        _last.update(running=True, at=time.strftime("%Y-%m-%dT%H:%M:%S"))
        items = [x for x in slateagent.pending(max_clips) if not only or x["clip_id"] == only]
        _log("run: %d clip(s), provider %s/%s model %s" % (len(items), c["provider"], c["mode"], model_of(c) or "default"))
        results = []
        for it in items:
            if not slateagent.enabled():
                break
            r = process_clip(it, c, dry)
            _log("clip %s -> %s" % (it["clip_name"], json.dumps({k: v for k, v in r.items() if k in ("result", "clear", "unsure", "why")})))
            results.append(r)
            if len(results) >= 2 and all(x["result"] == "error" for x in results[-2:]):         # the provider is down / logged out / refusing: stop, do not hammer it; the clips stay pending
                _log("run stopped: two provider errors in a row")
                break
        out ={"ok": True, "provider": c["provider"], "mode": c["mode"], "clips": len(items), "results": results}
        _last["result"] = {"clips": len(items), "filled": sum(1 for r in results if r["result"] == "filled"), "suggested": sum(1 for r in results if r["result"] == "suggested"),
                           "skipped": sum(1 for r in results if r["result"] == "skipped"), "errors": sum(1 for r in results if r["result"] == "error")}
        return out
    finally:
        _last["running"] = False
        if lock:
            lock.close()
        _run_lock.release()


class Job:
    """A run in a thread, shaped like a process for dit/slateagent (poll() is None while it runs)."""
    def __init__(self, **kw):
        self.result = None
        self.t = threading.Thread(target=self._go, kwargs=kw, daemon=True, name="dit-slate-ai")
        self.t.start()

    def _go(self, **kw):
        try:
            self.result = run_once(**kw)
        except Exception:
            log.exception("slate ai run")

    def poll(self):
        return None if self.t.is_alive() else 0


# ---------------------------------------------------------------------------------------------------------------- "Test with a sample slate"
SAMPLE = {"scene": "12A", "shot": "3", "take": "4"}


def sample_image(path):
    """A synthetic clapperboard (printed values, nothing real) so the user can check the chosen provider works before relying on it."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1200, 700), (235, 235, 230))
    d = ImageDraw.Draw(im)
    lab, val = ImageFont.load_default(size=44), ImageFont.load_default(size=150)
    d.rectangle([20, 20, 1180, 680], outline=(20, 20, 20), width=8)
    d.line([20, 340, 1180, 340], fill=(20, 20, 20), width=6)
    for x in (400, 800):
        d.line([x, 20, x, 680], fill=(20, 20, 20), width=6)
    for (x, y, label, key) in ((40, 40, "SCENE", "scene"), (420, 40, "SHOT", "shot"), (820, 40, "TAKE", "take")):
        d.text((x, y), label, font=lab, fill=(20, 20, 20))
        d.text((x + 40, y + 120), SAMPLE[key], font=val, fill=(10, 30, 120))
    d.text((40, 360), "PROD  SAMPLE", font=lab, fill=(20, 20, 20))
    im.save(path, "JPEG", quality=92)


def test_sample():
    """Ask the chosen provider to read the synthetic board. -> {ok, matched, answer, ms, error}. Costs one small request; sends only the synthetic image."""
    c = cfg()
    ok, why = ready(c)
    if not ok:
        return {"ok": False, "error": why, "note": why, "fields": {}, "confidence": None}
    scratch = scratch_dir()
    f = os.path.join(scratch, "slate-sample.jpg")
    sample_image(f)
    item = {"empty_fields": ["scene", "shot", "take"], "optional_fields": [], "neighbours": {}, "ocr_partial": {}, "ocr_maybe": {}}
    t0 = time.time()
    try:
        ans = parse_answer(ask(c, lambda names: build_prompt(item, names), [f], scratch))
    except Exception as e:
        er = redact(e, key_get(c["provider"]))
        return {"ok": False, "error": er, "note": er, "fields": {}, "confidence": None, "ms": int((time.time() - t0) * 1000)}
    clear, unsure, note = verdict(ans, item)
    got = {**unsure, **clear}
    matched = [k for k, v in SAMPLE.items() if got.get(k) == v]
    err = None if ans else "the AI gave no usable answer"
    # `fields` / `confidence` / `note` = what the page (Setup: Slates, "Test with a sample slate") shows: the values read, how many of the 3 were exactly right, and a plain note
    return {"ok": len(matched) == 3, "matched": matched, "wrong": [k for k, v in got.items() if v != SAMPLE.get(k)], "answer": {"clear": clear, "unsure": unsure}, "ms": int((time.time() - t0) * 1000),
            "error": err, "fields": got, "confidence": None, "note": err or ("" if len(matched) == 3 else "It read %d of 3 sample fields right." % len(matched))}
