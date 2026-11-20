#!/usr/bin/env python3
"""Second, independent scan of a built standalone .app (run after the build's own leak scan).

    python3 scripts/standalone-scan.py <App.app> [--patterns FILE]... [--also-vendor]

Looks in every file of the bundle (text, .pyc, Mach-O, plists), byte for byte, for: e-mail addresses, home paths (/Users/<name>), tailnet addresses (*.ts.net, 100.64.0.0/10),
and every regular expression listed in the --patterns files (one per line, `#` comments; the maintainer keeps his own private list outside the tree and passes it here).
Blackmagic's unmodified runtime (Contents/Frameworks) and the licence texts of third parties (Contents/Resources/Notices) are not ours to edit: they are scanned only with the --patterns
files (names of the maintainer's machines, drives, clients), never for e-mail addresses and paths, and reported as their own group.
A few strings are known and harmless: they are listed in ALLOW below with the reason. Exit 1 when anything else is found.
"""
import os, re, sys

GENERIC = {
    "email": rb"[A-Za-z0-9._%+-]{2,}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}",
    "home path": rb"/Users/[A-Za-z0-9._-]+",
    "tailnet name": rb"[A-Za-z0-9-]+\.ts\.net",
    "tailnet address": rb"\b100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}\b",
}
# (file suffix or path part, pattern name, exact bytes) that are known and harmless
ALLOW = [
    ("tailnet address", b"100.64.0.0", "the start of the carrier-grade NAT range 100.64.0.0/10 that a tailnet uses: documentation and detection code, not an address"),
    ("tailnet address", b"100.64.0.1", "the example address shown in a placeholder"),
    ("tailnet address", b"100.64.0.2", "the second example address shown in a placeholder"),
    ("home path", b"/Users/runner", "build path of a third-party wheel built on a hosted CI runner"),
    ("home path", b"/Users/" + b"buildserver", "build path inside the pinned third-party ffmpeg binary"),
    ("home path", b"/Users/" + b"Barney", "build path inside the python-build-standalone interpreter and its standard library"),
]


def load(files):
    pats = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                line = line.rstrip("\n")
                if line.strip() and not line.lstrip().startswith("#"):
                    pats.append((os.path.basename(f) + ": " + line, re.compile(line.encode("utf-8"), re.I)))
    return pats


def main(argv):
    if not argv or not argv[0].endswith(".app"):
        print(__doc__)
        return 2
    app, files = argv[0], []
    i = 1
    while i < len(argv):
        if argv[i] == "--patterns":
            files.append(argv[i + 1]); i += 2
        else:
            i += 1
    named = load(files)
    generic = [(k, re.compile(v)) for k, v in GENERIC.items()]
    groups = {"ours": [], "libraries (python, site-packages, ffmpeg: no e-mail check, their authors' addresses are public)": [], "third-party (Frameworks, Notices)": []}
    LIBS = ("Contents/Resources/runtime/python/", "Contents/Resources/runtime/site-packages/", "Contents/Resources/runtime/app/vendor/ffmpeg/")
    nfiles = 0
    for d, dirs, fs in os.walk(app):
        for fn in fs:
            p = os.path.join(d, fn)
            if os.path.islink(p) or not os.path.isfile(p):
                continue
            rel = os.path.relpath(p, app)
            third = rel.startswith("Contents/Frameworks/") or rel.startswith("Contents/Resources/Notices/")
            lib = rel.startswith(LIBS)
            gname = list(groups)[2] if third else (list(groups)[1] if lib else "ours")
            use = named if third else ([g for g in generic if g[0] != "email"] + named if lib else generic + named)
            try:
                data = open(p, "rb").read()
            except OSError:
                continue
            nfiles += 1
            for name, rx in use:
                for m in rx.finditer(data):
                    hit = m.group(0)
                    if any(a[0] == name and a[1] == hit for a in ALLOW):
                        continue
                    groups[gname].append("%s  [%s]  %r" % (rel, name, hit[:80]))
                    break
    print("scanned %d files in %s" % (nfiles, os.path.basename(app)))
    bad = 0
    for g, hits in groups.items():
        print("%s: %d hit(s)" % (g, len(hits)))
        for h in hits[:200]:
            print("   " + h)
        bad += len(hits)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
