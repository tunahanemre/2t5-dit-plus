#!/usr/bin/env python3
"""Make an extracted REDline folder run WITHOUT the REDCINE-X PRO installer (no admin rights needed).

REDline links the Qt frameworks by the absolute path /Library/Application Support/red/Frameworks/..., which only the installer can create. This tool rewrites those load
commands in a COPY to `@executable_path/Frameworks/...` (the frameworks sit next to the binary) and re-signs every changed file ad hoc (a changed Mach-O must be re-signed on
Apple silicon). Idempotent: a folder that is already relocated is left alone. Usage: relocate_redline.py <folder holding REDline and Frameworks/>  (run with python3 -I)."""
import os, subprocess, sys

OLD = "/Library/Application Support/red/Frameworks/"
NEW = "@executable_path/Frameworks/"


def macho(p):
    try:
        with open(p, "rb") as f:
            return f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xce\xfa\xed\xfe")
    except OSError:
        return False


def deps(p):
    r = subprocess.run(["/usr/bin/otool", "-L", p], capture_output=True, text=True)
    return [l.strip().split(" (")[0] for l in r.stdout.splitlines()[1:] if l.strip()]


def ids(p):
    r = subprocess.run(["/usr/bin/otool", "-D", p], capture_output=True, text=True)
    return [l.strip() for l in r.stdout.splitlines()[1:] if l.strip()]


def main(root):
    changed = 0
    for dp, dn, fn in os.walk(root):
        for n in fn:
            p = os.path.join(dp, n)
            if os.path.islink(p) or not macho(p):
                continue
            todo = [d for d in deps(p) if d.startswith(OLD)]
            idold = [i for i in ids(p) if i.startswith(OLD)]
            if not todo and not idold:
                continue
            cmd = ["/usr/bin/install_name_tool"]
            for d in todo:
                cmd += ["-change", d, NEW + d[len(OLD):]]
            for i in idold:
                cmd += ["-id", NEW + i[len(OLD):]]
            subprocess.run(cmd + [p], check=True, capture_output=True)
            subprocess.run(["/usr/bin/codesign", "--force", "-s", "-", p], check=True, capture_output=True)
            changed += 1
    print("relocated %d files" % changed)


if __name__ == "__main__":
    main(sys.argv[1])
