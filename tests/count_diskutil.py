"""proof tool: run any command (a pytest run, a tests/ui_*.py page script) and count the drive-tool processes (diskutil, hdiutil, mdutil, ioreg -c IOUSB...) that START while it runs,
by what their parent is. Usage:  python tests/count_diskutil.py [--label X] [--json out.json] -- <command ...>

Parent classes:  server   = a DIT+ server (server.py) a test started. Its PROBES (diskutil info / list, hdiutil info, the ioreg USB walk) MUST be zero: that is the incident. Its MUTATIONS (the
                            read-only remount of a card, a Mount click, an erase) run for real but only on a volume the test attached itself; they are reported as server_mutate.
                 harness  = pytest / a page script / any other python of the test process (it attaches and detaches its OWN images and registers them in the fake volume registry)
                 other    = anything else (launchd, a shell)
Exit code: the command's own, or 3 when a server-parent drive tool was seen (so it can gate a run).
Sampling is a process-table poll every 0.1 s: a process that lives shorter than that and is never in a poll is missed, so the number is a floor; the gateway's own calls.log (DIT_TEST_FAKE_DIR) is
the exact count of what the app itself ran for real and is printed too."""
import json, os, subprocess, sys, time

TOOLS = ("diskutil", "hdiutil", "mdutil", "tmutil", "system_profiler")


def table():
    out = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    rows = {}
    for ln in out.splitlines():
        p = ln.strip().split(None, 2)
        if len(p) == 3 and p[0].isdigit() and p[1].isdigit():
            rows[int(p[0])] = (int(p[1]), p[2])
    return rows


def is_tool(cmd):
    a = cmd.split()
    if not a:
        return False
    names = [os.path.basename(x) for x in a[:4]]
    if any(n in TOOLS for n in names[:1]) or (names[0] == "caffeinate" and any(n in TOOLS for n in names)):
        return True
    return names[0] == "ioreg" and "IOUSBHostDevice" in cmd


PROBE_VERBS = ("info", "list", "activity", "apfs")


def kind_of(cmd):
    """'probe' = asks what is there (diskutil info / list, hdiutil info, the ioreg USB walk, system_profiler, mdutil -s); 'mutate' = mounts, unmounts, ejects, erases, attaches, detaches."""
    a = [os.path.basename(x) for x in cmd.split()]
    for i, n in enumerate(a[:6]):
        if n in TOOLS:
            verb = next((x.lower() for x in a[i + 1:] if not x.startswith("-")), "")
            return "probe" if (n in ("system_profiler", "mdutil") or verb in PROBE_VERBS) else "mutate"
    return "probe"                                  # the ioreg USB walk


def parent_class(rows, ppid):
    cmd = rows.get(ppid, (0, ""))[1]
    if "server.py" in cmd:
        return "server"
    if "python" in cmd.lower() or "pytest" in cmd:
        return "harness"
    return "other"


def main(argv):
    label, jout = "run", None
    while argv and argv[0].startswith("--") and argv[0] != "--":
        if argv[0] == "--label":
            label = argv[1]; argv = argv[2:]
        elif argv[0] == "--json":
            jout = argv[1]; argv = argv[2:]
        else:
            break
    if argv and argv[0] == "--":
        argv = argv[1:]
    import shutil, tempfile
    env = dict(os.environ)
    fake = env["DIT_TEST_FAKE_DIR"] = tempfile.mkdtemp(prefix="ditfake-count-")          # the tool owns the registry folder, so it can read the gateway's own log afterwards
    p = subprocess.Popen(argv, env=env)
    seen = {}
    t0 = time.time()
    while p.poll() is None:
        rows = table()
        mine = {p.pid}                                      # only this run's own process tree: other agents' tests on the same Mac are not counted
        grew = True
        while grew:
            grew = False
            for pid, (ppid, _c) in rows.items():
                if ppid in mine and pid not in mine:
                    mine.add(pid); grew = True
        for pid, (ppid, cmd) in rows.items():
            if pid in mine and pid not in seen and is_tool(cmd):
                seen[pid] = {"ppid": ppid, "class": parent_class(rows, ppid), "kind": kind_of(cmd), "cmd": cmd[:160], "parent_cmd": rows.get(ppid, (0, ""))[1][:100]}
        time.sleep(0.1)
    dur = time.time() - t0
    by = {}
    for v in seen.values():
        by[v["class"]] = by.get(v["class"], 0) + 1
    srv = [v for v in seen.values() if v["class"] == "server"]
    res = {"label": label, "seconds": round(dur, 1), "exit": p.returncode, "drive_tool_processes": len(seen), "by_parent": by,
           "server_probe": sum(1 for v in srv if v["kind"] == "probe"), "server_mutate": sum(1 for v in srv if v["kind"] == "mutate"),
           "per_minute": round(len(seen) / max(dur / 60, 1e-9), 1), "server_samples": srv[:6]}
    def lines(n):
        try:
            return [x.rstrip("\n") for x in open(os.path.join(fake, n)) if x.strip()]
        except OSError:
            return []
    calls = lines("calls.log")
    kinds = {}
    for x in calls:
        k = x.split("\t")[2] if x.count("\t") >= 2 else "?"
        kinds[k] = kinds.get(k, 0) + 1
    res["gateway_calls"] = kinds                    # register = the test's own image (harness), real = a mutation on a test volume by the app, discover/refresh = the app asked once, fake-miss = answered "not a volume"
    res["tripwire_hits"] = len(lines("tripwire.log"))
    if jout:                                          # the gateway's own log next to the json, for the report
        with open(jout.replace(".json", ".calls.log"), "w") as f:
            f.write("\n".join(calls) + "\n")
    shutil.rmtree(fake, ignore_errors=True)
    print("COUNT-DISKUTIL " + json.dumps(res))
    if jout:
        with open(jout, "w") as f:
            json.dump(res, f, indent=1)
    if res["server_probe"]:
        return 3 if not p.returncode else p.returncode
    return p.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
