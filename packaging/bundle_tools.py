#!/usr/bin/env python3
"""Helpers for scripts/build-bundle.sh (stdlib only; run with the bundled Python:  python3.12 -I bundle_tools.py <cmd> ...).

  machos <dir>                         one Mach-O file path per line (magic-byte check; symlinks are not followed)
  manifest <runtime-dir> <out.json> <version> <build-id>
                                       writes MANIFEST.json: every Mach-O with arch + minimum macOS, the floor (the maximum), wheels, ffmpeg checksums
  floor <runtime-dir> <app-binary>     prints "<floor> <binary that sets it>" over the runtime and the shell binary
  ffpin <runtime>     write the post-sign sha256 of ffmpeg/ffprobe into the bundle manifests
  toolcheck <runtime> fail unless meta.tool("ffmpeg") and meta.tool("ffprobe") resolve in the bundle
  leakscan <dir> <regex> [<regex>...]  lists files (text, .pyc, binaries except ffmpeg/ffprobe) containing the pattern; exit 1 if any
"""
import hashlib, json, os, re, subprocess, sys, time

MAGICS = {b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}


def is_macho(path):
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return False
        with open(path, "rb") as f:
            head = f.read(8)
        if head[:4] not in MAGICS:
            return False
        if head[:4] in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):          # fat header vs a Java class file: a fat file has a small arch count
            return int.from_bytes(head[4:8], "big") < 20
        return True
    except OSError:
        return False


def walk_machos(root):
    for d, _dirs, files in os.walk(root):
        for fn in files:
            p = os.path.join(d, fn)
            if is_macho(p):
                yield p


def vtool(path):
    """-> (minos string or None, sdk or None) from the first LC_BUILD_VERSION / LC_VERSION_MIN_MACOSX."""
    out = subprocess.run(["/usr/bin/vtool", "-show-build", path], capture_output=True, text=True).stdout
    m = re.search(r"minos\s+([\d.]+)", out) or re.search(r"version\s+([\d.]+)", out)
    s = re.search(r"sdk\s+([\d.]+)", out)
    return (m.group(1) if m else None), (s.group(1) if s else None)


def archs(path):
    r = subprocess.run(["/usr/bin/lipo", "-archs", path], capture_output=True, text=True)
    return r.stdout.split() if r.returncode == 0 else ["?"]


def vkey(v):
    return tuple(int(x) for x in v.split("."))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def floor_of(roots):
    best, who = "0", None
    for root in roots:
        files = [root] if os.path.isfile(root) else list(walk_machos(root))
        for p in files:
            v, _ = vtool(p)
            if v and vkey(v) > vkey(best):
                best, who = v, p
    return best, who


def cmd_manifest(runtime, out, version, build_id):
    items, floor, who = [], "0", None
    for p in sorted(walk_machos(runtime)):
        v, sdk = vtool(p)
        items.append({"file": os.path.relpath(p, runtime), "archs": archs(p), "minos": v, "sdk": sdk})
        if v and vkey(v) > vkey(floor):
            floor, who = v, os.path.relpath(p, runtime)
    wheels = sorted(d[:-len(".dist-info")] for d in os.listdir(os.path.join(runtime, "site-packages")) if d.endswith(".dist-info"))
    ff = {}
    for n in ("ffmpeg", "ffprobe"):
        p = os.path.join(runtime, "app", "vendor", "ffmpeg", n)
        if os.path.isfile(p):
            ff[n] = sha256(p)
    data = {"product": "2T5 DIT+", "version": version, "build": build_id, "built": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "arch": "arm64", "macos_floor_runtime": floor, "floor_set_by": who, "wheels": wheels, "ffmpeg_sha256": ff,
            "machos": len(items), "binaries": items}
    with open(out, "w") as f:
        json.dump(data, f, indent=1)
    print("manifest: %d Mach-O files, runtime floor macOS %s (set by %s)" % (len(items), floor, who))


def cmd_leakscan(root, pats):
    rx = re.compile("|".join(p.encode() for p in pats).encode() if False else b"|".join(p.encode() for p in pats), re.I)
    skip = {"ffmpeg", "ffprobe"}
    bad = []
    for d, _dirs, files in os.walk(root):
        for fn in files:
            p = os.path.join(d, fn)
            if fn in skip or os.path.islink(p):
                continue
            try:
                with open(p, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            m = rx.search(data)
            if m:
                bad.append((os.path.relpath(p, root), m.group(0).decode("utf-8", "replace")))
    for rel, hit in bad:
        print("LEAK %s  (%s)" % (rel, hit))
    return 1 if bad else 0


def cmd_ffpin(rt):
    """After ad hoc signing: the signature changes the bytes, and dit/meta.py re-hashes ffmpeg / ffprobe against vendor/ffmpeg/MANIFEST.json at run time. Write the POST-sign sha256 into the
    bundle's own manifest (the pre-sign pin stays as `pre_sign_sha256`, used only by the build's download check), and refresh runtime/MANIFEST.json."""
    mp = os.path.join(rt, "app", "vendor", "ffmpeg", "MANIFEST.json")
    with open(mp) as f:
        man = json.load(f)
    ff = {}
    for n in ("ffmpeg", "ffprobe"):
        e = man["files"][n]
        e.setdefault("pre_sign_sha256", e["sha256"])
        e["sha256"] = ff[n] = sha256(os.path.join(rt, "app", "vendor", "ffmpeg", n))
    with open(mp, "w") as f:
        json.dump(man, f, indent=2); f.write("\n")
    rp = os.path.join(rt, "MANIFEST.json")
    if os.path.isfile(rp):
        with open(rp) as f:
            rm = json.load(f)
        rm["ffmpeg_sha256"] = ff
        with open(rp, "w") as f:
            json.dump(rm, f, indent=2); f.write("\n")
    print("ffmpeg/ffprobe pinned after signing: %s" % ", ".join("%s %s" % (n, h[:16]) for n, h in ff.items()))
    return 0


def cmd_toolcheck(rt):
    """Run the bundle's own `python -m dit.meta --selftest` with the bundle's Python: tool('ffmpeg') and tool('ffprobe') must RESOLVE (checksum), not just run."""
    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join([os.path.join(rt, "app"), os.path.join(rt, "site-packages")])}
    r = subprocess.run([os.path.join(rt, "python", "bin", "python3.12"), "-s", "-m", "dit.meta", "--selftest"], capture_output=True, text=True, env=env, cwd=os.path.join(rt, "app"))
    print(r.stdout.strip() + (("\n" + r.stderr.strip()) if r.returncode else ""))
    return r.returncode


def main(a):
    if not a:
        print(__doc__); return 2
    c = a[0]
    if c == "ffpin":
        return cmd_ffpin(a[1])
    if c == "toolcheck":
        return cmd_toolcheck(a[1])
    if c == "machos":
        for p in walk_machos(a[1]):
            print(p)
    elif c == "manifest":
        cmd_manifest(*a[1:5])
    elif c == "floor":
        v, who = floor_of(a[1:3]); print(v, who)
    elif c == "leakscan":
        return cmd_leakscan(a[1], a[2:])
    else:
        print(__doc__); return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
