"""Lint: a form handler must READ every typed value at the moment of the click or submit, before its first await (fix/form-read-at-click, 2026-11-11).
Why: after an await the page can have been drawn again (a tab revalidation, a poll, an optimistic paint), and the field is then a NEW, empty element: "Type a camera name first" with
the name typed. The lint finds, in every ui/*.js, each async function and flags a form-input read that comes AFTER the function's own first await (or `.then(`).
A read through a captured variable (`e.target.value`, `inp.value` where inp was found before the await) is fine: the old element keeps its text. The bug is a fresh query after the await:
`$('#x').value`, `document.getElementById('x').value`, `form.querySelector(..).value`, v('#x'), DITModelPick/DITProjDetails.read(). That is what this flags.
What counts as a read: .value .checked .selectedOptions .selectedIndex .files[ .valueAsNumber, the local v('#id') helper, DIT*.read*( helpers, FormData.
A line may carry the marker  /* read-ok: <why> */  (or `// read-ok: <why>`) when the receiver is not a form field or the element is a node the function itself made.
Own level only: reads inside a nested function are checked as part of THAT function (a fresh event handler declared inside an async init is a new gesture).
usage: python3 tests/lint_form_reads.py [file.js ...]   (no args = every ui/*.js);  exit 1 on any violation."""
import glob, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(HERE, "..", "ui")
READ = re.compile(r"\.(?:value|checked|selectedOptions|selectedIndex|valueAsNumber)\b(?!\s*(?:=(?!=)|\+=|-=))|\.files\s*\[|\bv\s*\(\s*['\"`]|\bDIT(?:ModelPick|ProjDetails)\.read[A-Za-z]*\s*\(|\bnew\s+FormData\b")
QDECL = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:\$\$?\(|document\.getElementById|[\w.$]*querySelector\()")
CASE = re.compile(r"\bcase\b[^:;{}]*:|\bdefault\s*:")
AWAIT = re.compile(r"\bawait\b|\.then\s*\(")
PREV_REGEX_OK = set("(,=:[!&|?{};+-*%<>~^") | {""}


def strip(src):
    """Blank comments and string contents (same length, newlines kept); keep ${...} code of templates. Regex literals are blanked too."""
    out = list(src); n = len(src); i = 0
    stack = []                       # template nesting: brace depth inside ${ }
    last = ""                        # last significant char, to tell a regex literal from a division

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n": out[k] = " "
    while i < n:
        c = src[i]
        if stack and stack[-1][0] == "code":
            if c == "{": stack[-1][1] += 1
            elif c == "}":
                if stack[-1][1] == 0:
                    stack.pop(); i += 1; last = "`"; i = tpl(src, out, i, stack, blank); continue
                stack[-1][1] -= 1
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i); j = n if j < 0 else j; blank(i, j); i = j; continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2); j = n if j < 0 else j + 2; blank(i, j); i = j; continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            blank(i + 1, j); i = j + 1; last = c; continue
        if c == "`":
            i = tpl(src, out, i + 1, stack, blank); last = "`"; continue
        if c == "/" and (last in PREV_REGEX_OK or re.search(r"(?:\breturn|\btypeof|\bcase)\s*$", src[max(0, i - 8):i])):
            j = i + 1; cls = False
            while j < n and src[j] != "\n":
                if src[j] == "\\": j += 2; continue
                if src[j] == "[": cls = True
                elif src[j] == "]": cls = False
                elif src[j] == "/" and not cls: break
                j += 1
            blank(i + 1, j); i = j + 1; last = "/"; continue
        if not c.isspace(): last = c
        i += 1
    return "".join(out)


def tpl(src, out, i, stack, blank):
    """inside a template literal from i: blank text up to the closing backtick or the next ${ ; returns the index to continue from"""
    n = len(src); j = i
    while j < n:
        if src[j] == "\\": j += 2; continue
        if src[j] == "`": blank(i, j); return j + 1
        if src[j] == "$" and j + 1 < n and src[j + 1] == "{":
            blank(i, j); stack.append(["code", 0]); return j + 2
        j += 1
    blank(i, n); return n


def match(s, i, o, c):
    d = 0
    for k in range(i, len(s)):
        if s[k] == o: d += 1
        elif s[k] == c:
            d -= 1
            if d == 0: return k
    return len(s) - 1


def match_back(s, i, o, c):
    d = 0
    for k in range(i, -1, -1):
        if s[k] == c: d += 1
        elif s[k] == o:
            d -= 1
            if d == 0: return k
    return 0


def functions(s):
    """[(body_start, body_end, is_async)] for arrow functions and function expressions/declarations"""
    fx = []
    for m in re.finditer(r"=>", s):
        i = m.start(); k = i - 1
        while k >= 0 and s[k].isspace(): k -= 1
        if k >= 0 and s[k] == ")":
            p = match_back(s, k, "(", ")"); q = p - 1
        else:
            p = k
            while p > 0 and (s[p - 1].isalnum() or s[p - 1] in "_$"): p -= 1
            q = p - 1
        while q >= 0 and s[q].isspace(): q -= 1
        is_async = s[max(0, q - 4):q + 1] == "async" and (q < 5 or not (s[q - 5].isalnum() or s[q - 5] in "_$"))
        b = i + 2
        while b < len(s) and s[b].isspace(): b += 1
        if b < len(s) and s[b] == "{": e = match(s, b, "{", "}")
        else:
            d = 0; e = b
            while e < len(s):
                ch = s[e]
                if ch in "([{": d += 1
                elif ch in ")]}":
                    if d == 0: break
                    d -= 1
                elif ch in ",;" and d == 0: break
                e += 1
            e -= 1
        fx.append((b, e, is_async))
    for m in re.finditer(r"\bfunction\b\s*\*?\s*[A-Za-z_$0-9]*\s*\(", s):
        p = m.end() - 1; pe = match(s, p, "(", ")"); b = pe + 1
        while b < len(s) and s[b].isspace(): b += 1
        if b >= len(s) or s[b] != "{": continue
        e = match(s, b, "{", "}"); q = m.start() - 1
        while q >= 0 and s[q].isspace(): q -= 1
        fx.append((b, e, s[max(0, q - 4):q + 1] == "async"))
    for m in re.finditer(r"\basync\s+([A-Za-z_$][\w$]*)\s*\(", s):             # async method shorthand
        if m.group(1) == "function": continue
        p = m.end() - 1; pe = match(s, p, "(", ")"); b = pe + 1
        while b < len(s) and s[b].isspace(): b += 1
        if b < len(s) and s[b] == "{": fx.append((b, match(s, b, "{", "}"), True))
    return fx


def operand_end(s, i, e):
    """index where the first await's own operand ends: its arguments are evaluated BEFORE the function suspends, so a read inside `await act('/x', { a: v('#a') })` is fine"""
    k = i; m = AWAIT.match(s, i); k = m.end()
    d = 0
    while k <= e:
        ch = s[k]
        if ch in "([{": d += 1
        elif ch in ")]}":
            if d == 0: return k
            d -= 1
        elif d == 0 and (ch in ";,?" or s.startswith("&&", k) or s.startswith("||", k) or s.startswith("??", k)): return k
        k += 1
    return e


def reach(s, a, b, e):
    """last index the code after the await at `a` can still reach: if the smallest enclosing block (not the function body) has its own `return` after the await, control leaves that block
    for good (an `if (x) { await ..; return; }` branch is not 'before' the code after it); a following catch / finally clause is still reachable"""
    opens = []                                    # enclosing { positions, innermost last
    d = 0; k = b + 1; stack = []
    while k < a:
        if s[k] == "{": stack.append(k)
        elif s[k] == "}" and stack: stack.pop()
        k += 1
    for o in reversed(stack):
        c = match(s, o, "{", "}")
        depth = 0; has = False
        for k in range(o + 1, c):
            if s[k] == "{": depth += 1
            elif s[k] == "}": depth -= 1
            elif depth == 0 and k > a and s.startswith("return", k) and not (s[k + 6].isalnum() or s[k + 6] in "_$"): has = True; break
        if has:
            lim = c
            while True:
                m = re.compile(r"\s*(?:catch\s*(?:\([^)]*\))?|finally)\s*\{").match(s, lim + 1)
                if not m: break
                lim = match(s, m.end() - 1, "{", "}")
            return lim
    return e


def scan_text(src, name="?"):
    s = strip(src); lines = src.split("\n"); fx = functions(s); bad = []
    for (b, e, is_async) in fx:
        if not is_async: continue
        nested = [(x, y) for (x, y, _) in fx if x > b and y < e]
        own = lambda pos: not any(x <= pos <= y for (x, y) in nested)
        aw = [m.start() for m in AWAIT.finditer(s, b, e + 1) if own(m.start())]
        if not aw: continue
        ends = [operand_end(s, a, e) for a in aw]
        lims = [reach(s, a, b, e) for a in aw]
        cases = [m.start() for m in CASE.finditer(s, b, e + 1) if own(m.start())]
        # a field looked up AFTER the first await and read afterwards:  const i = $('#x'); ... i.value
        late = {}
        for dm in QDECL.finditer(s, ends[0], e + 1):
            if own(dm.start()): late[dm.group(1)] = dm.start()
        hits = list(READ.finditer(s, ends[0], e + 1))
        for nm_, at in late.items():
            for m2 in re.finditer(r"\b" + re.escape(nm_) + r"\.(?:value|checked|selectedOptions|selectedIndex|valueAsNumber)\b(?!\s*(?:=(?!=)|\+=|-=))", s[at:e + 1]):
                class _M:                                                       # a match-like record at the absolute position
                    def __init__(self, pos): self._p = pos
                    def start(self): return self._p
                    def group(self, i): return "x"
                hits.append(_M(at + m2.start()))
        for m in hits:
            if not own(m.start()): continue
            r = m.start()
            if m.group(0)[0] == "." and s[r - 1] not in ")]": continue          # a read through a variable that was captured earlier (an event target, a field found at the click) keeps its typed value: only a fresh QUERY after the await can find a new, empty element
            lastcase = max([c for c in cases if c < r], default=None)
            # a switch case is its own path: only an await before the switch or inside THIS case comes first
            if not any(en <= r <= lim and (lastcase is None or a > lastcase or (cases and a < cases[0])) for a, en, lim in zip(aw, ends, lims)): continue
            ln = s.count("\n", 0, m.start())
            if "read-ok" in lines[ln]: continue
            bad.append((name, ln + 1, lines[ln].strip()[:150]))
    seen = set(); out = []
    for v in bad:
        if (v[1]) not in seen: seen.add(v[1]); out.append(v)
    return out


def scan_files(paths):
    res = []
    for p in paths:
        with open(p, encoding="utf-8") as f: res += scan_text(f.read(), os.path.basename(p))
    return res


def self_test():
    """the lint must catch the bug shape and must not cry wolf on the good shape"""
    good = "document.addEventListener('click', async (e) => { const nm = v('#a'), g = $('#b').checked; const r = await act('/x', { nm, g }); if (r) { const f = $('#a'); f.value = ''; } });"
    bad1 = "document.addEventListener('click', async (e) => { const r = await api('/x'); const nm = v('#a'); });"
    bad2 = "async function f() { await poll(); return $('#q').value; }"
    bad3 = "const h = async () => { api('/z').then(() => { }); const t = $('#c').checked; };"
    nested = "async function init() { await load(); el.addEventListener('click', () => { go(el.value); }); }"
    return [not scan_text(good), bool(scan_text(bad1)), bool(scan_text(bad2)), bool(scan_text(bad3)), not scan_text(nested)]


if __name__ == "__main__":
    if not all(self_test()): print("lint self-test FAILED", self_test()); sys.exit(2)
    files = sys.argv[1:] or sorted(glob.glob(os.path.join(UI, "*.js")))
    r = scan_files(files)
    for f, ln, t in r: print("%s:%d  %s" % (f, ln, t))
    print("%d form read(s) after an await in %d file(s)" % (len(r), len(files)))
    sys.exit(1 if r else 0)
