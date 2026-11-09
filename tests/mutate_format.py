"""Mutation checks of "Format a backup drive" (spec 10.4). Run by hand:

    ~/.2t5-dit/test-venv/bin/python tests/mutate_format.py            # all
    ~/.2t5-dit/test-venv/bin/python tests/mutate_format.py M5 M19     # some
    ~/.2t5-dit/test-venv/bin/python tests/mutate_format.py --check    # only prove every anchor text is in the source exactly once

It copies the tracked and untracked (not ignored) files of this repository into a THROWAWAY copy in the sandbox (never the repository itself), applies one text patch at a time to that
copy, and runs the named test(s) there. A mutation is KILLED when the tests fail with it applied (and they pass without it: the baseline run). A mutation that survives, a patch whose
anchor is not found exactly once, or a run that errors instead of failing is reported, and the script exits non-zero. A mutation that cannot be killed is removed from the list, not
left to make the script impossible. Disk images only (the tests attach sandbox images; nothing here touches a real drive)."""
import os, shutil, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MUT = os.environ.get("DIT_MUTATION_COPY", __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/format-mut")
PY = os.environ.get("DIT_TEST_PY", os.path.expanduser("~/.2t5-dit/test-venv/bin/python"))
DF = "dit/driveformat.py"
SV = "server.py"
T = "tests/"
F_ = T + "test_format_facts.py"
D_ = T + "test_format_drive.py"
L_ = T + "test_format_flow.py"
C_ = T + "test_format_copies.py"
R_ = T + "test_format_routes.py"
N_ = T + "test_never_format.py"

# id, what, file, old text (exactly once), new text, [pytest node ids or -k expressions]
M = [
    ("M1", "drop R-2 (card layout)", DF, 'lay = _step(perm, "card_layout", lambda: rd.card_layout(mount, deep=not sentinel))', "lay = None", [D_ + "::test_camera_folders_at_the_root_refuse_card_layout[DCIM]"]),
    ("M2", "restore the size escape in the card scan", DF, "m = marker_at(low, mount)  ", "m = marker_at(low, mount) if os.statvfs(mount).f_blocks * os.statvfs(mount).f_frsize <= 1100 * 10**9 else None  ", [D_ + "::test_a_big_drive_with_dcim_is_still_refused_no_size_escape"]),
    ("M3", "drop R-3 (remembered as a card)", DF, 'if _step(perm, "card_remembered", lambda: _card_remembered(v, f)):', "if False:", [D_ + "::test_remembered_as_a_card_in_any_form"]),
    ("M4", "drop the R-4 / R-5 tells", DF, 'if _step(perm, "card_media", lambda: _card_media(f, sentinel)):', "if False:", [D_ + "::test_hardware_tells_reach_the_decision"]),
    ("M4b", "drop the card-sized tell", DF, 'if 0 < f["capacity"] <= CARD_SIZE_TELL and f["ejectable"]:', "if False:", [D_ + "::test_hardware_tells_reach_the_decision"]),
    ("M5", "protected names from the env only (drop the hard-coded set)", DF, "if any(r.match(s) for r in _PROTECTED_RES) or s in {guard._norm(x) for x in PROTECTED_NAMES}:", "if False:",
     [F_ + "::test_hard_coded_names_protect_with_the_env_lists_empty"]),
    ("M6", "use NEVER_CARD_NAME_RE (4TEX## would be protected)", DF, 'r"^ARCH\\d.*$"', 'r"^4TEX?\\d.*$"', [F_ + "::test_near_misses_are_formattable_by_name"]),
    ("M7", "evaluate R-15 before R-11", DF, '    h = []\n    for p in f["other"]:\n        if p["id"] == f["device"]:', '    h = list(_partition_hits(f))\n    for p in f["other"]:\n        if p["id"] == f["device"]:',
     [F_ + "::test_a_sibling_slice_with_a_protected_name_or_uuid_is_refused_before_the_partition_model"]),
    ("M8", "drop R-12 (boot / internal)", DF, 'if f["internal"] or f["boot"]:\n        h.append(hit("boot_internal"))', 'if False:\n        h.append(hit("boot_internal"))', [F_ + "::test_boot_disk_is_refused_through_every_physical_store"]),
    ("M9", "generic system check before R-10", DF, '    if is_drive_copy_volume(*names):\n        h.append(hit("drive_copy"))\n    if protected_name(*names):\n        h.append(hit("protected_name"))',
     '    if protected_name(*names):\n        h.append(hit("protected_name"))\n    if is_drive_copy_volume(*names):\n        h.append(hit("drive_copy"))', [F_ + "::test_the_drive_copy_is_refused_whether_or_not_drive_copy_is_enabled"]),
    ("M10", "match job_dest by root text only", DF, 'if db.one("SELECT 1 FROM job j JOIN job_dest jd ON jd.job_id=j.id WHERE jd.drive_id IN (%s) AND j.state IN (%s) LIMIT 1" % (q, q_states), ids + list(states)):', "if False:",
     [D_ + "::test_every_open_job_state_blocks_by_drive_identity_not_by_root_text[running]"]),
    ("M11", "drop the unmount probe", DF, 'st, detail = _step(wait, "unmount", lambda: rd.unmount_probe(f["device"], mount)) or ("failed", "")', 'st, detail = ("free", "")', [D_ + "::test_a_volume_with_an_open_file_is_busy_and_is_left_mounted"]),
    ("M11b", "exempt Finder", DF, 'quiet = {"mds",', 'quiet = {"finder", "mds",', [D_ + "::test_finder_is_not_exempt_and_lsof_failure_refuses"]),
    ("M12a", "keep-2 off by one (>= 2 to >= 1)", DF, "if len(have) < 2:", "if len(have) < 1:", [C_ + "::test_one_copy_is_not_enough"]),
    ("M12b", "count the Drive copy and a protected drive", DF, 'if early_protected(names, v.get("volume_uuid"), v.get("hw_serial")) or guard.silent_system(*names, uuid=v.get("volume_uuid")):\n            continue', "if False:\n            continue",
     [C_ + "::test_the_drive_copy_and_a_protected_drive_never_count"]),
    ("M12c", "count an erased / skipped / pending copy", DF, 'cs = [c for c in cands if not roles[c["key"]] or (effective_state(r["job"], roles[c["key"]], states[roles[c["key"]]].get(rel)) == "verified")]', "cs = list(cands)",
     [C_ + "::test_an_erased_copy_never_counts_again", C_ + "::test_a_ledger_copy_that_is_not_verified_does_not_count[skipped]"]),
    ("M12d", "count a second copy on the same physical disk", DF, 'have[c["whole"]] = c["name"]', 'have[c["name"]] = c["name"]', [C_ + "::test_two_copies_on_the_same_physical_disk_are_one"]),
    ("M13", "skip the copy_erased flip", DF, 'n_erased = flip_copies(f1, "formatted", who, ref)', "n_erased = 0", [L_ + "::test_copy_erased_ending_assignments_and_choice"]),
    ("M14", "drop R-22 (the other Mac is using it)", DF, 'if ps == "using":', "if False:", [D_ + "::test_peer_using_and_stale"]),
    ("M15", "drop R-24 (partial protected lists)", DF, "if lists_missing():", "if False:", [F_ + "::test_partial_env_lists_turn_format_off"]),
    ("M16", "swallow a check exception (treat as pass)", DF, '        hits.append(hit("check_failed:" + name))\n        return None', "        return None", [D_ + "::test_a_check_that_raises_is_a_refusal_not_a_pass"]),
    ("M17", "skip the re-probe at arm", DF, 'f = read_facts({**v, "mount": s.mount})\n        except Exception:\n            raise FormatError(409, "changed", TEXT["changed"])', 'f = s.facts\n        except Exception:\n            raise FormatError(409, "changed", TEXT["changed"])',
     [L_ + "::test_a_swap_between_review_and_arm_is_refused"]),
    ("M18", "skip the re-probe at run", DF, 'res = evaluate(self, {**v, "mount": s.mount}, self.rd, probe_busy=True, since=s.t0_iso, exempt_index=True, session_id=s.id)\n            if res["hits"]:\n                raise Refused(res["hits"])',
     'res = {"hits": [], "facts": f0, "ticks": []}\n            if res["hits"]:\n                raise Refused(res["hits"])', [D_ + "::test_a_change_after_arm_stops_the_run"]),
    ("M19", "skip the identity gate inside _erase", DF, "    if now != reviewed:\n        raise Changed", "    if False:\n        raise Changed", [L_ + "::test_a_swap_between_the_review_and_the_erase_is_caught_inside_erase"]),
    ("M20", "pass the mount path to the erase instead of the device id", DF, 'DISKUTIL, "eraseVolume", fmt, new_name, dev]', 'DISKUTIL, "eraseVolume", fmt, new_name, reviewed["mount"]]', [L_ + "::test_happy_path_per_combination[HFS+J-GPTSPUD-JHFS+]"]),
    ("M21a", "skip the countdown time check", DF, 'if now < s.armed["at"] + s.armed["countdown"]:', "if False:", [L_ + "::test_countdown_window_and_single_use"]),
    ("M21b", "lower the server floor", DF, "COUNTDOWN_FLOOR_S = 5\nRUN_WINDOW_S = 10", "COUNTDOWN_FLOOR_S = 0\nRUN_WINDOW_S = 10", [L_ + "::test_the_server_floor_cannot_be_lowered"]),
    ("M22", "case-fold the typed name", DF, 'if typed != (nfc(f["volume_name"]).strip() or "Untitled"):', 'if typed.lower() != (nfc(f["volume_name"]).strip() or "Untitled").lower():', [L_ + "::test_arm_checks_token_typed_name_ticks_and_fields"]),
    ("M23a", "skip tick checking", DF, ("if want - set(given):", "if {t[\"id\"] for t in res[\"ticks\"]} - set(given):"), ("if False:", "if False:"), [L_ + "::test_ticks_missing_are_a_409_and_extra_known_ticks_are_ignored"]),
    ("M23b", "accept forged tick ids", DF, "if any(x not in known for x in given):", "if False:", [L_ + "::test_arm_checks_token_typed_name_ticks_and_fields"]),
    ("M24a", "accept a route without Origin", SV, "if path in FORMAT_ORIGIN_REQUIRED and not origin:", "if False:", [R_ + "::test_every_post_needs_the_cookie_the_origin_and_no_forwarding"]),
    ("M24b", "accept a route without the page token", SV, 'if PAGE_TOKEN is not None and not h._page_ok():\n        raise driveformat.FormatError(403, "page"', 'if False:\n        raise driveformat.FormatError(403, "page"', [R_ + "::test_every_post_needs_the_cookie_the_origin_and_no_forwarding"]),
    ("M24c", "accept the read-only (tailnet) address", SV, 'if h.read_only:\n        raise driveformat.FormatError(403, "owner"', 'if False:\n        raise driveformat.FormatError(403, "owner"', [R_ + "::test_every_post_needs_the_cookie_the_origin_and_no_forwarding"]),
    ("M24d", "accept forwarding headers", SV, ("if _forwarded(self.headers):\n                    return", "if _forwarded(h.headers):\n        raise driveformat.FormatError(403, \"forwarded\""), ("if False:\n                    return", "if False:\n        raise driveformat.FormatError(403, \"forwarded\""), [R_ + "::test_every_post_needs_the_cookie_the_origin_and_no_forwarding"]),
    ("M25a", "skip the hold before the list", DF, 'self.idx.running[key] = {"files": 0, "format": True}              # the hold: no re-index of this drive can start', "pass", [L_ + "::test_list_before_erase_and_marker_and_audit_before_diskutil_starts"]),
    ("M25b", "erase without saving the list first", DF, "files = self.idx.current_files(key)\n            if files:\n                aid =", "files = []\n            if files:\n                aid =", [L_ + "::test_list_before_erase_and_marker_and_audit_before_diskutil_starts"]),
    ("M26", "swallow a file-list failure", DF, "if errs or sn != an or sb != ab or used < ab:", "if False:", [L_ + "::test_a_file_added_after_the_review_means_no_erase"]),
    ("M27", "write the audit / marker after the erase", DF, "    if before_start:\n        before_start(argv)", "    if False:\n        before_start(argv)", [L_ + "::test_list_before_erase_and_marker_and_audit_before_diskutil_starts"]),
    ("M28a", "call a whole-disk erase", DF, "VERBS_OK = (", 'ZZ_BAD = [DISKUTIL, "eraseDisk", "ExFAT", "X", "disk9"]\nVERBS_OK = (', [N_ + "::test_no_shipped_file_can_erase_or_format_a_disk"]),
    ("M28b", "add shell=True", DF, "def _dsk(verb, *args, timeout=30):", "def _dsk(verb, *args, timeout=30):\n    subprocess.run('true', shell=True)", [N_ + "::test_the_module_cannot_delete_rename_kill_or_use_a_shell"]),
    ("M28c", "add a second erase site", DF, "VERBS_OK = (", 'ZZ_BAD = [DISKUTIL, "eraseVolume", "JHFS+", "X", "disk9s1"]\nVERBS_OK = (', [N_ + "::test_no_shipped_file_can_erase_or_format_a_disk"]),
    ("M29", "images-only mode accepts a non-sandbox disk", DF, 'ok = f["disk_image"] and f["image_backing"] and os.path.realpath(f["image_backing"]).startswith(sandbox_root() + os.sep)', 'ok = f["disk_image"]',
     [F_ + "::test_images_only_mode_accepts_only_a_sandbox_image"]),
    ("M30", "allow an unclassified drive", DF, '    if is_quarantined(f["volume_uuid"], f["serial"]):\n        return "quarantined"\n    return None', '    if is_quarantined(f["volume_uuid"], f["serial"]):\n        return "quarantined"\n    return "any"',
     [D_ + "::test_only_a_sentinel_or_a_remembered_backup_answer_is_eligible"]),
    ("M31", "R-23 trusts `complete` and ignores the note", DF, 'return not note.get("skipped") and not note.get("errors")', "return True", [D_ + "::test_a_fresh_index_that_failed_refuses"]),
    ("M32", "verify accepts a surviving old name", DF, '    if left:\n        return {"ok": False, "mounted": True, "device": dev, "mount": mount, "reason": "old items remain', '    if False:\n        return {"ok": False, "mounted": True, "device": dev, "mount": mount, "reason": "old items remain',
     [L_ + "::test_verify_allows_housekeeping_and_catches_a_surviving_old_name"]),
]


def sync():
    """Copy the repository (tracked + untracked, not ignored) into the throwaway copy."""
    os.makedirs(MUT, exist_ok=True)
    out = subprocess.run(["git", "-C", ROOT, "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, check=True).stdout.splitlines()
    lst = os.path.join(MUT, ".files-from")
    open(lst, "w").write("\n".join(f for f in out if os.path.exists(os.path.join(ROOT, f))) + "\n")
    subprocess.run(["rsync", "-a", "--files-from=" + lst, ROOT + "/", MUT + "/"], check=True)


def run_tests(ids, timeout=900):
    env = dict(os.environ, DIT_NO_GUI_OPEN="1", DIT_NO_MACOS_NOTIFY="1")
    try:
        r = subprocess.run([PY, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider"] + [os.path.join(MUT, i) for i in ids], cwd=MUT, capture_output=True, text=True, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    return r.returncode, (r.stdout or "")[-1500:] + (r.stderr or "")[-300:]


def main(argv):
    want = [a for a in argv if not a.startswith("--")]
    check = "--check" in argv
    sync()
    bad = []
    for mid, what, rel, old, new, ids in M:
        if want and mid not in want:
            continue
        p = os.path.join(MUT, rel)
        src = open(p).read()
        olds, news = (old if isinstance(old, tuple) else (old,)), (new if isinstance(new, tuple) else (new,))      # a tuple = several patches in one mutation (a check that is made in two places)
        n = 1 if all(src.count(o) == 1 for o in olds) else 0
        if n != 1:
            print("%-5s ANCHOR  %s: the text occurs %d times" % (mid, what, n)); bad.append(mid); continue
        if check:
            print("%-5s anchor ok  %s" % (mid, what)); continue
        base_rc, base_out = run_tests(ids)
        if base_rc != 0:
            print("%-5s BASELINE FAILS  %s\n%s" % (mid, what, base_out)); bad.append(mid); continue
        mutated = src
        for o, nw in zip(olds, news):
            mutated = mutated.replace(o, nw, 1)
        open(p, "w").write(mutated)
        try:
            rc, out = run_tests(ids)
        finally:
            open(p, "w").write(src)
        if rc == 1:
            print("%-5s killed     %s" % (mid, what))
        elif rc == 0:
            print("%-5s SURVIVED   %s  (%s)" % (mid, what, ", ".join(ids))); bad.append(mid)
        else:
            print("%-5s ERROR rc=%s  %s\n%s" % (mid, rc, what, out)); bad.append(mid)
        sys.stdout.flush()
    if check:
        print("\n%s" % ("%d anchor(s) wrong: %s" % (len(bad), ", ".join(bad)) if bad else "all anchors found exactly once"))
    else:
        print("\n%d mutation(s) not killed or broken: %s" % (len(bad), ", ".join(bad)) if bad else "\nall mutations killed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
