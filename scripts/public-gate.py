#!/usr/bin/env python3
"""Public hygiene gate (stdlib only). Run it from the repository root, in CI before every release:

    python3 scripts/public-gate.py [--repo .]

Checks (generic patterns only; the maintainers run a stricter private gate over the whole history before every push):
  * every text file of the checked-out tree
  * every commit message, author and committer of all history: exactly one identity, no co-author or session trailers
Exit 0 = clean, 1 = hits (printed as file or commit, pattern name, line; the matched text is never printed), 2 = could not run."""
import argparse, os, re, subprocess, sys

NOREPLY = "users.noreply.github.com"
SELF = ("scripts/public-gate.py", "tests/test_public_gate.py")


def _p(*parts):
    return "".join(parts)


# every pattern is assembled from pieces so this file does not match itself
PATTERNS = [
    ("e-mail address", re.compile(r"[A-Za-z0-9._%+-]+@(?!(?:[A-Za-z0-9-]+\.)*(?:users\.noreply\.github\.com|example\.(?:com|org|net)|localhost)\b)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"), True),
    ("home folder of a person", re.compile(r"/Users/(?!user\b|runner\b|Shared\b|name\b|you\b|me\b|someone\b)[A-Za-z][A-Za-z0-9._-]+"), False),
    ("private drive name", re.compile(_p("/Volumes/2", "T5"), re.I), False),
    ("Google Drive account folder", re.compile(_p("GoogleDrive", "-")), False),
    ("tailnet host or address", re.compile(_p(r"\.tail[0-9a-f]{4,}\.ts", r"\.net|\b100\.78\.")), False),
    ("secrets folder", re.compile(_p(r"\.2t5", "-secrets|2t5-", "secrets"), re.I), False),
    ("Telegram bot token", re.compile(r"\b[0-9]{8,10}:AA[A-Za-z0-9_-]{30,}"), False),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), False),
    ("API key", re.compile(r"\bsk-(?:ant|proj)-[A-Za-z0-9_-]{20,}"), False),
    ("cloud access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), False),
    ("private key block", re.compile(_p("BEGIN [A-Z ]*PRIVATE", " KEY")), False),
    ("AI session link or scratch folder", re.compile(_p(r"claude\.ai/code/", "session|claude-", "501|/private/tmp/", "claude"), re.I), False),
    ("internal ticket or standard id", re.compile(_p(r"\bASK-\d{3,}|\bSTD-[a-z]+-", r"\d{3}\b")), False),
    ("per-user temp folder of a Mac", re.compile(r"/private/var/folders/(?!xx/)[a-z0-9]{2}/[A-Za-z0-9_]{10,}"), False),
]
MSG_ONLY = [
    ("co-author trailer", re.compile(_p(r"^\s*Co-Authored", "-By:"), re.I | re.M)),
    ("session trailer", re.compile(_p(r"^\s*Claude", "-Session:"), re.I | re.M)),
]


def git(repo, *a):
    r = subprocess.run(["git", "-C", repo] + list(a), capture_output=True)
    if r.returncode != 0:
        print("public-gate: git %s failed: %s" % (a[0], r.stderr.decode("utf-8", "replace").strip()), file=sys.stderr)
        sys.exit(2)
    return r.stdout


def scan_text(text, where, hits, extra=()):
    for name, rx, *_ in list(PATTERNS) + [(n, r, False) for n, r in extra]:
        m = rx.search(text)
        if m:
            hits.append("%s: %s (line %d)" % (where, name, text.count("\n", 0, m.start()) + 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    a = ap.parse_args()
    repo = os.path.abspath(a.repo)
    hits = []
    files = [f for f in git(repo, "ls-files", "-z").decode("utf-8", "replace").split("\0") if f]
    if not files:
        print("public-gate: no tracked files", file=sys.stderr)
        sys.exit(2)
    scanned = 0
    for f in files:
        if f in SELF:
            continue
        p = os.path.join(repo, f)
        try:
            data = open(p, "rb").read()
        except OSError:
            continue
        if b"\0" in data[:8000]:
            continue
        scanned += 1
        scan_text(data.decode("utf-8", "replace"), f, hits)
    raw = git(repo, "log", "--all", "--format=%H%x00%an%x00%ae%x00%cn%x00%ce%x00%B%x01").decode("utf-8", "replace")
    idents, commits = set(), 0
    for rec in raw.split("\x01"):
        rec = rec.strip("\n")
        if not rec:
            continue
        parts = rec.split("\0", 5)
        if len(parts) < 6:
            continue
        commits += 1
        h, an, ae, cn, ce, body = parts
        idents.add((an, ae, cn, ce))
        if not ae.endswith(NOREPLY) or not ce.endswith(NOREPLY):
            hits.append("commit %s: author or committer address is not the noreply address" % h[:10])
        scan_text(body + "\n" + an + "\n" + cn, "commit " + h[:10], hits, MSG_ONLY)
    if len(idents) > 1:
        hits.append("history: %d different author/committer identities (expected 1)" % len(idents))
    print("public-gate: %d text files, %d commits, %d identity" % (scanned, commits, len(idents)))
    for h in hits[:80]:
        print("HIT", h)
    print("RESULT: %s" % ("%d hits" % len(hits) if hits else "clean"))
    sys.exit(1 if hits else 0)


if __name__ == "__main__":
    main()
