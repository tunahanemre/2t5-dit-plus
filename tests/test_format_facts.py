"""Format a backup drive: the facts-first checks, on GOLDEN diskutil plists and synthetic facts (spec 10.0 / 10.2). No disk is attached here and nothing is read from a drive.

The golden fixtures (tests/fixtures/diskutil/*.json) are `diskutil info -plist` / `list -plist` captures of SANDBOX DISK IMAGES only (tests/capture_format_plists.py). The shapes of real hardware
(an internal NVMe, a USB SSD, an SD card in a reader, a CFexpress reader, a Thunderbolt enclosure, a Fusion pair) are DERIVED from those captures by changing exactly the fields the checks read
(bus, Internal, Removable, Ejectable, SolidState, media name, size, the physical stores): no agent reads a real drive. The hardware proof of those checks is the first live format of one
spare drive by the maintainer."""
import copy, json, os
import pytest
import testenv  # noqa: F401
from dit import config, driveformat as df, guard

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "diskutil")
SANDBOX_IMG = os.path.join(os.path.realpath(os.environ.get("DIT_TEST_ROOT", __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-server")), "x.dmg")


@pytest.fixture(autouse=True)
def modes(monkeypatch):
    monkeypatch.delenv("DIT_FORMAT_IMAGES_ONLY", raising=False)           # real mode unless a test says otherwise
    monkeypatch.setenv("DIT_FORMAT_SANDBOX_ROOT", os.path.dirname(SANDBOX_IMG))


def fx(name):
    return json.load(open(os.path.join(FIX, name + ".json")))


def facts(name, mutate=None, boot=("disk0", "disk3"), image=True, v=None):
    d = copy.deepcopy(fx(name))
    if mutate:
        mutate(d)
    wholes = list(d["winfos"])
    imgs = [{"image-path": SANDBOX_IMG, "wholes": set(wholes) | ({d["info"]["DeviceIdentifier"].split("s")[0]} if d["info"].get("APFSPhysicalStores") else set())}] if image else []
    return df.facts_from_plists(v or d["v"], d["info"], d["winfos"], d["lists"], d["container_list"], imgs, set(boot))


def usb_ssd(d, bus="USB", internal=False, removable=False, ejectable=True, size=2_000_398_934_016, media="Samsung PSSD T7", ssd=True):
    """Derive a real-hardware shape from a captured image: the fields the checks read."""
    for w in d["winfos"].values():
        w.update(BusProtocol=bus, Internal=internal, Removable=removable, RemovableMedia=removable, Ejectable=ejectable, MediaName=media, SolidState=ssd, TotalSize=size)
    d["info"].update(BusProtocol=bus, Internal=internal, Removable=removable, Ejectable=ejectable)
    for w, lst in d["lists"].items():
        e = [x for x in lst["AllDisksAndPartitions"] if x["DeviceIdentifier"] == w][0]
        e["Size"] = size
        if e.get("Partitions"):
            e["Partitions"][-1]["Size"] = size - sum(p["Size"] for p in e["Partitions"][:-1]) - 4096


def codes(hits):
    return [h["code"] for h in hits]


def real_mode_clean(name="hfs_gpt"):
    """The captured image, re-shaped as a USB SSD, run through real mode: nothing to refuse at stage 0b."""
    return facts(name, usb_ssd, image=False)


# ---- the golden plists parse the way the checks need --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name,scheme,kind,nparts", [("hfs_gpt", "GPT", "hfs", 1), ("exfat_gpt", "GPT", "exfat", 1), ("apfs_gpt", "GPT", "apfs", 1), ("exfat_mbr", "MBR", "exfat", 1),
                                                    ("fat32_mbr", "MBR", "msdos", 1), ("hfs_apm", "APM", "hfs", 2)])
def test_golden_plists_parse(name, scheme, kind, nparts):
    f = facts(name)
    assert f["scheme"] == scheme and f["fs_kind"] == kind and len(f["partitions"]) == nparts and f["device"].startswith("disk") and f["capacity"] > 0
    assert f["disk_image"] and f["image_backing"] == SANDBOX_IMG and f["mounted"] and f["writable"] and not f["internal"] and not f["boot"]
    assert f["volume_uuid"] and f["whole"] and f["wholes"] == [f["whole"]]
    if kind == "apfs":
        assert f["container"] and f["apfs_volumes"] and f["device"].startswith(f["container"])
        assert f["whole"] != f["container"]                                                    # the physical disk is the store's disk, not the synthesized container


def test_the_apple_map_helper_slice_and_efi_are_not_data_partitions():
    f = facts("hfs_apm")
    assert [p["content"] for p in f["partitions"]] == ["Apple_partition_map", "Apple_HFS"]
    assert df._partition_hits(f) == []


def test_a_bare_disk_with_no_partition_map_is_the_disk_utility_case():
    f = facts("hfs_nomap")
    assert f["bare"] and f["scheme"] is None
    assert codes(df._partition_hits(f)) == ["no_partition_map"]
    assert df.hit("no_partition_map")["text"] == "A new drive macOS cannot write to. Initialize it in Disk Utility, then come back."


# ---- stage 0b: the facts-only checks (real mode and images-only mode exclude each other) ----------------------------------------------------------
def test_a_clean_external_drive_has_no_stage0_hit_in_real_mode():
    assert df.stage0b(real_mode_clean()) == []
    assert df.stage0b(facts("exfat_gpt", usb_ssd, image=False)) == []
    assert df.stage0b(facts("apfs_gpt", usb_ssd, image=False)) == []
    assert df.stage0b(facts("hfs_apm", usb_ssd, image=False)) == []


def test_real_mode_refuses_every_disk_image():
    f = facts("hfs_gpt")
    assert "image_mode" in codes(df.stage0b(f)) and "not_external" in codes(df.stage0b(f))


def test_images_only_mode_accepts_only_a_sandbox_image(monkeypatch):
    monkeypatch.setenv("DIT_FORMAT_IMAGES_ONLY", "1")
    assert df.stage0b(facts("hfs_gpt")) == []                                                 # a sandbox image
    assert "image_mode" in codes(df.stage0b(facts("hfs_gpt", image=False)))                    # an image whose backing file is unknown
    other = facts("hfs_gpt")
    other["image_backing"] = "/Users/someone/Downloads/installer.dmg"
    assert "image_mode" in codes(df.stage0b(other))
    other["image_backing"] = os.path.dirname(SANDBOX_IMG) + "-evil/x.dmg"                      # a sibling folder that merely starts with the same text
    assert "image_mode" in codes(df.stage0b(other))
    assert "image_mode" in codes(df.stage0b(real_mode_clean()))                                # a real (non-image) drive is refused in images-only mode


@pytest.mark.parametrize("label,mut,expect", [
    ("internal NVMe", lambda d: usb_ssd(d, bus="PCI-Express", internal=True, removable=False, ejectable=False), {"boot_internal", "not_external"}),
    ("SATA hard disk", lambda d: usb_ssd(d, bus="SATA", internal=False), {"not_external"}),
    ("unknown bus", lambda d: usb_ssd(d, bus=None), {"not_external"}),
    ("Apple Fabric", lambda d: usb_ssd(d, bus="Apple Fabric", internal=True), {"boot_internal", "not_external"}),
])
def test_boot_internal_and_not_external_from_the_plist(label, mut, expect):
    f = facts("hfs_gpt", mut, image=False)
    assert expect <= set(codes(df.stage0b(f))), label


def test_boot_disk_is_refused_through_every_physical_store():
    f = facts("hfs_gpt", usb_ssd, image=False, boot=("disk0", "disk17"))
    wh = f["whole"]
    f = facts("hfs_gpt", usb_ssd, image=False, boot=("disk0", wh))
    assert "boot_internal" in codes(df.stage0b(f))
    # an APFS volume whose SECOND physical store is a boot disk (a Fusion / pooled set): refused (the first store alone is not enough)
    def fusion(d):
        usb_ssd(d)
        d["info"]["APFSPhysicalStores"] = [{"APFSPhysicalStore": "disk40s2"}, {"APFSPhysicalStore": d["info"]["APFSPhysicalStores"][0]["APFSPhysicalStore"]}]
        d["winfos"]["disk40"] = copy.deepcopy(list(d["winfos"].values())[0]); d["lists"]["disk40"] = copy.deepcopy(list(d["lists"].values())[0])
    f = facts("apfs_gpt", fusion, image=False, boot=("disk0", "disk40"))
    assert len(f["wholes"]) == 2 and f["boot"]
    h = codes(df.stage0b(f))
    assert "boot_internal" in h and "partition_model" in h                                       # also refused as a pooled set


def test_the_boot_volume_info_resolves_every_apfs_store():
    info = {"DeviceIdentifier": "disk3s1s1", "APFSPhysicalStores": [{"APFSPhysicalStore": "disk0s2"}, {"APFSPhysicalStore": "disk9s2"}]}
    assert df.boot_wholes_from_info(info) == {"disk0", "disk9", "disk3"}
    assert df.boot_wholes_from_info({"DeviceIdentifier": "disk1s1"}) == {"disk1"}


@pytest.mark.parametrize("label,mut", [
    ("extra partition", lambda d: [lst["AllDisksAndPartitions"][0]["Partitions"].append({"Content": "Apple_HFS", "DeviceIdentifier": "disk17s2", "Size": 1000, "VolumeName": "OTHER"}) for lst in d["lists"].values()]),
    ("unreadable slice", lambda d: [lst["AllDisksAndPartitions"][0]["Partitions"].append({"DeviceIdentifier": "disk17s3", "Size": 1000}) for lst in d["lists"].values()]),
    ("raid member", lambda d: [lst["AllDisksAndPartitions"][0]["Partitions"].append({"Content": "Apple_RAID", "DeviceIdentifier": "disk17s3", "Size": 1000}) for lst in d["lists"].values()]),
    ("trailing free space", lambda d: [lst["AllDisksAndPartitions"][0].update(Size=lst["AllDisksAndPartitions"][0]["Size"] * 2) for lst in d["lists"].values()] and [w.update(TotalSize=w["TotalSize"] * 2) for w in d["winfos"].values()]),
])
def test_partition_model_refuses_extra_slices_and_unaccounted_space(label, mut):
    f = facts("hfs_gpt", lambda d: (usb_ssd(d), mut(d)), image=False)
    assert "partition_model" in codes(df.stage0b(f)), label


def test_an_apfs_container_with_a_second_user_volume_is_refused():
    def two(d):
        usb_ssd(d)
        d["container_list"]["AllDisksAndPartitions"][0]["APFSVolumes"].append({"DeviceIdentifier": "disk21s2", "VolumeName": "Second", "VolumeUUID": "11111111-2222-3333-4444-555555555555"})
    f = facts("apfs_gpt", two, image=False)
    assert "partition_model" in codes(df.stage0b(f))
    ok = facts("apfs_gpt", lambda d: (usb_ssd(d), d["container_list"]["AllDisksAndPartitions"][0]["APFSVolumes"].append({"DeviceIdentifier": "disk21s3", "VolumeName": "Preboot"})), image=False)
    assert df.stage0b(ok) == []                                                                # Preboot / Recovery / VM are helper volumes


def test_not_mounted_read_only_or_locked():
    f = real_mode_clean(); f["mounted"] = False
    assert "not_mounted" in codes(df.stage0b(f))
    f = real_mode_clean(); f["writable"] = False
    assert "not_mounted" in codes(df.stage0b(f))
    f = real_mode_clean(); f["locked"] = True
    assert "not_mounted" in codes(df.stage0b(f))


def test_a_sibling_slice_with_a_protected_name_or_uuid_is_refused_before_the_partition_model():
    def sib(name, uuid):
        def m(d):
            usb_ssd(d)
            for lst in d["lists"].values():
                lst["AllDisksAndPartitions"][0]["Partitions"].append({"Content": "Apple_HFS", "DeviceIdentifier": "disk17s2", "Size": 1000, "VolumeName": name, "VolumeUUID": uuid})
        return m
    for nm, uid in (("STUDIO-ARCHIVE-A", None), ("STUDIO-SYS-77", None), ("ARCH05", None), ("A001", None), ("Whatever", "00000000-0000-0000-0000-000000000001")):
        h = codes(df.stage0b(facts("hfs_gpt", sib(nm, uid), image=False)))
        assert h[0] == "sibling_protected" and "partition_model" in h, (nm, h)                  # M7: the sibling code comes first, not multi_volume
    # an UNMOUNTED sibling (no MountPoint) counts the same
    assert "sibling_protected" in codes(df.stage0b(facts("hfs_gpt", sib("STUDIO-VAULT-B", None), image=False)))


# ---- card look-alikes: the facts the hardware tells use (not evaluated for images) -----------------------------------------------------------------
def test_card_tells_from_the_plist():
    f = facts("exfat_mbr", lambda d: usb_ssd(d, bus="USB", removable=True, size=128 * 10**9, media="Generic SD/MMC Card Reader"), image=False)
    assert df._card_media(f, True) is True                                                      # removable: a card in a reader
    f = facts("hfs_gpt", lambda d: usb_ssd(d, removable=False, media="Generic SD/MMC Card Reader"), image=False)
    assert df._card_media(f, True)                                                              # the product string says card reader
    f = facts("hfs_gpt", lambda d: usb_ssd(d, removable=False, media="CFexpress Type B reader"), image=False)
    assert df._card_media(f, True)
    f = facts("exfat_mbr", lambda d: usb_ssd(d, media="Some USB drive"), image=False); f["volume_name"] = "NO NAME"
    assert df._card_media(f, True)                                                              # two soft tells: a camera default name + MBR exFAT
    f = facts("exfat_mbr", lambda d: usb_ssd(d, media="Some USB drive"), image=False); f["volume_name"] = "4TEX01"
    assert not df._card_media(f, True)                                                          # one soft tell alone is not enough
    f = facts("hfs_gpt", lambda d: usb_ssd(d, media="Samsung PSSD T7"), image=False)
    assert not df._card_media(f, True)                                                          # a USB SSD is not a card


# ---- the protected lists: hard-coded, next to the env ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["STUDIO-SYS-01", "STUDIO-SYS-02", "STUDIO-SYS-03", "STUDIO-SYS-04", "STUDIO-VAULT-A", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-A", "STUDIO-ARCHIVE-B", "STUDIO-VAULT-A", "STUDIO-VAULT-B", "ARCH05", "ARCH09", "A001", "A001 1", "a001", "STUDIO-SYS-04 1 2",
                                  "ARCH05", "ARCH05 2", "A001_BACKUP", "STUDIO-anything", "ＳＴＵＤＩＯ-STUDIO-SYS-01"])
def test_protected_names_are_recognised_in_every_form(name):
    assert df.protected_name(name), name
    assert "protected_name" in [h["code"] for h in df.early_protected((name,), None)]


@pytest.mark.parametrize("name", ["4TEX01", "4TEX12", "4TEX99", "T7 Spare", "LaCie 2", "Untitled", "BACKUP-1", "MyWHITE-A", "4TX01", "B001"])
def test_near_misses_are_formattable_by_name(name, monkeypatch):
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ("STUDIO-SYS-01", "A001"))
    assert not df.protected_name(name), name
    assert df.early_protected((name,), None) == []


def test_hard_coded_names_protect_with_the_env_lists_empty(monkeypatch):
    for attr in ("EXCLUDED_VOLUMES", "SYSTEM_VOLUMES", "EXCLUDED_UUIDS"):
        monkeypatch.setattr(config, attr, ())
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "")
    for nm in df.PROTECTED_NAMES:
        h = df.early_protected((nm,), None)
        assert h and h[0]["code"] == "protected_name", nm                                      # M5: the row asserts protected_name, not lists_missing
    assert df.lists_missing()                                                                   # and the env lists are reported as missing for everything else
    assert df.protected_uuid("00000000-0000-0000-0000-000000000001")
    assert len(df.PROTECTED_UUIDS) >= 1 and all(df.PROTECTED_UUIDS)                              # the constants are not empty


def test_protected_uuid_and_serial_prefix(monkeypatch):
    assert [h["code"] for h in df.early_protected(("T7",), "00000000-0000-0000-0000-000000000001")] == ["protected_uuid"]
    monkeypatch.setattr(df, "PROTECTED_SERIAL_PREFIXES", ("WDC-4TB",))
    assert [h["code"] for h in df.early_protected(("T7",), None, "wdc-4tb-123")] == ["protected_uuid"]
    monkeypatch.setattr(config, "EXCLUDED_UUIDS", ("AAAAAAAA-0000-0000-0000-000000000000",))
    assert df.protected_uuid("aaaaaaaa-0000-0000-0000-000000000000")
    assert not df.protected_uuid("bbbbbbbb-0000-0000-0000-000000000000")


def test_the_drive_copy_is_refused_whether_or_not_drive_copy_is_enabled(monkeypatch):
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "2T5-ZZ-MIRROR")
    from dit import db
    for on in (False, True):
        monkeypatch.setattr(guard, "drive_copy_enabled", lambda on=on: on)
        h = df.early_protected(("2T5-ZZ-MIRROR 1",), None)
        assert h[0]["code"] == "drive_copy", on                                                # M9: drive_copy, even when the name also matches another list


def test_partial_env_lists_turn_format_off(monkeypatch):
    assert not df.lists_missing()                                                               # the test environment carries the maintainer lists
    monkeypatch.setattr(config, "SYSTEM_VOLUMES", ("STUDIO-SYS-02",))
    assert df.lists_missing()
    monkeypatch.undo()
    monkeypatch.setattr(config, "EXCLUDED_VOLUMES", ("A001",))
    assert df.lists_missing()
    monkeypatch.undo()
    monkeypatch.setattr(config, "EXCLUDED_UUIDS", ())                                           # 2026-11-10: a protected UUID no longer has to sit in an exclusion list (a backup drive can be format-protected)
    assert not df.lists_missing()
    monkeypatch.undo()
    monkeypatch.setattr(df, "PROTECTED_UUIDS", ("not-a-uuid",))                                  # a malformed entry still fails closed
    assert df.lists_missing()
    assert "lists_missing" in [h["code"] for h in df.settings_hits()]


# ---- the texts ---------------------------------------------------------------------------------------------------------------------------------------------
def test_every_refusal_has_a_text_in_us_english_and_waiting_flags():
    for code in df.ORDER + ["protected_name", "protected_uuid", "drive_copy", "sibling_protected", "boot_internal", "not_external", "image_mode", "partition_model", "no_partition_map", "lists_missing", "setting_off",
                            "fenced", "run_context", "not_eligible", "changed", "archive_failed", "name_bad", "name_taken", "name_protected", "stale", "early"]:
        h = df.hit(code, "X")
        assert h["text"] and "%" not in h["text"], code
    assert df.hit("in_use_job")["clears_by_waiting"] and df.hit("in_use_app", "Premiere")["text"] == "Premiere is using this drive. Close it, then try again."
    assert not df.hit("keep_two", 14)["clears_by_waiting"] and df.hit("keep_two", 14)["text"].startswith("14 clips would have fewer than 2 copies.")
    assert df.hit("check_failed:the_index")["text"] == "DIT+ could not check the index, so it will not format this drive. Try again, or use Disk Utility."
    assert df.hit("card_layout", "DCIM")["text"].startswith("This drive has camera folders on it (DCIM). DIT+ never formats a camera card.")
    assert df.ORDER.index("keep_two") < df.ORDER.index("in_use_job")                              # permanent first, then the ones that clear by waiting


# ---- names and choices ---------------------------------------------------------------------------------------------------------------------------------
class _Ctx:
    class hub:
        vols = {}
    class idx:
        @staticmethod
        def _c():
            raise RuntimeError("no index")


def test_name_suggestion_and_checks():
    f = real_mode_clean(); f["capacity"] = 2_000_398_934_016; f["volume_name"] = "T7 Spare"
    assert df.suggest_name(f, set()) == "2TEX01"
    assert df.suggest_name(f, {guard._norm("2TEX01"), guard._norm("2TEX02")}) == "2TEX03"
    f["capacity"] = 4_000_787_030_016
    assert df.suggest_name(f, set()) == "4TEX01"
    f["volume_name"] = "4TEX07"; assert df.suggest_name(f, {guard._norm("4TEX01")}) == "4TEX07"       # already in his style: keep it
    f["volume_name"] = "T7"; f["capacity"] = 500 * 10**9; assert df.suggest_name(f, set()) is None   # below 0.9 TB: no suggestion
    f["capacity"] = 960 * 10**9; assert df.suggest_name(f, set()) == "1TEX01"                          # 0.9 TB and up rounds to 1
    t = {guard._norm("Taken")}
    assert df.name_problem("4TEX01", f, t) is None and df.name_problem("Taken", f, t) == "name_taken" and df.name_problem("TAKEN", f, t) == "name_taken"
    assert df.name_problem("ARCH05", f, t) == "name_protected" and df.name_problem("A001", f, t) == "name_protected" and df.name_problem("STUDIO-C", f, t) == "name_protected"
    assert df.name_problem("Untitled", f, t) == "name_taken"
    for bad in ("", "-x", "a b", "toolongname12", "ü", "a/b", None, "x" * 12):
        assert df.name_problem(bad, f, t) == "name_bad", bad
    assert df.name_problem("A" * 11, f, t) is None


def test_choices_follow_the_proven_table():
    def c(name, **kw):
        f = facts(name, usb_ssd, image=False)
        f.update(kw)
        return {x["id"]: x for x in df.choices_for(f, set())["formats"]}
    h = c("hfs_gpt")
    assert h["JHFS+"]["enabled"] and h["JHFS+"]["default"] and h["ExFAT"]["enabled"] and not h["APFS"]["enabled"] and "APFS can only replace an APFS volume" in h["APFS"]["why_disabled"]
    a = c("apfs_gpt")
    assert a["APFS"]["enabled"] and a["APFS"]["default"] and not a["JHFS+"]["enabled"] and not a["ExFAT"]["enabled"]
    for name in ("exfat_gpt", "exfat_mbr", "fat32_mbr", "hfs_apm"):
        x = c(name)
        assert x["JHFS+"]["enabled"] and x["ExFAT"]["enabled"] and not x["APFS"]["enabled"], name
    big = c("hfs_gpt", capacity=df.EXFAT_MAX_BYTES + 1)
    assert not big["ExFAT"]["enabled"] and "not offered above" in big["ExFAT"]["why_disabled"] and big["JHFS+"]["enabled"]
    assert set(df.ALLOWED_COMBOS[("GPT", "apfs")]) == {"APFS"} and ("MBR", "apfs") not in df.ALLOWED_COMBOS
    rot = c("apfs_gpt", solid_state=False)
    assert rot["APFS"]["warning"]


# ---- public build: no studio names in the code; an EMPTY protected list fails closed ----------------------------------------------------------------
def test_an_empty_protected_list_turns_format_off_and_the_generic_checks_still_refuse(monkeypatch, tmp_path):
    for attr in ("EXCLUDED_VOLUMES", "SYSTEM_VOLUMES", "EXCLUDED_UUIDS"):
        monkeypatch.setattr(config, attr, ())
    monkeypatch.setattr(config, "DRIVE_COPY_VOLUME", "")
    monkeypatch.setattr(df, "PROTECTED_NAMES", ())
    monkeypatch.setattr(df, "PROTECTED_UUIDS", frozenset())
    monkeypatch.setattr(df, "PROTECTED_SERIAL_PREFIXES", ())
    monkeypatch.setattr(df, "_PROTECTED_RES", [])
    monkeypatch.setattr(df, "REQUIRED_EXCLUDED", ())
    monkeypatch.setattr(df, "REQUIRED_SYSTEM", ())
    assert df.protected_list_empty() and df.lists_missing()
    assert "lists_missing" in [h["code"] for h in df.settings_hits()]                    # Format is off on a Mac with no protected list
    # the boot disk, an internal disk, a look-alike with no sentinel: refused whatever the list holds
    f = facts("hfs_gpt", usb_ssd, image=False, boot=("disk0", facts("hfs_gpt")["whole"]))
    assert "boot_internal" in codes(df.stage0b(f))
    f = facts("hfs_gpt", lambda d: usb_ssd(d, bus="PCI-Express", internal=True, ejectable=False), image=False)
    assert {"boot_internal", "not_external"} <= set(codes(df.stage0b(f)))
    # a name that WOULD have been protected is protected by nothing now, but the stage-0/1 checks above do not depend on it; the self-test says the list is empty
    from dit import formatselftest
    monkeypatch.setattr(config, "STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DIT_FORMAT_SELFTEST", "1")
    rec = formatselftest.run()
    assert rec["ok"] is False and rec["protected_list"] == "empty" and rec["error"] == "The list of protected drives is empty on this Mac, so Format is off."
    assert formatselftest.blocks()


def test_the_names_come_from_the_environment_not_from_the_code(monkeypatch):
    import re
    src = open(df.__file__).read()
    pats = [l.rstrip("\n") for l in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "leak-patterns.txt")) if l.strip()] if os.path.exists(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "leak-patterns.txt")) else []
    rx = re.compile("|".join(pats), re.I) if pats else None
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for rel in ("dit/driveformat.py", "dit/formatselftest.py", "dit/atomicfile.py", "ui/format.js", "ui/format.css"):
        t = open(os.path.join(root, rel)).read()
        assert not (rx and rx.search(t)), (rel, rx.search(t).group(0))
    assert "/Volumes/STUDIO" not in src and "WS-0" not in src and "A001" not in src and "ARCH0" not in src
    for key in ("DIT_FORMAT_PROTECTED_RE", "DIT_FORMAT_PROTECTED_NAMES", "DIT_FORMAT_PROTECTED_UUIDS", "DIT_FORMAT_PROTECTED_SERIALS", "DIT_FORMAT_REQUIRED_EXCLUDED", "DIT_FORMAT_REQUIRED_SYSTEM"):
        assert key in src and key in open(os.path.join(root, "bin", "install_env.py")).read(), key
    monkeypatch.delenv("DIT_FORMAT_SANDBOX_ROOT", raising=False); monkeypatch.delenv("DIT_TEST_ROOT", raising=False)
    assert df.sandbox_root() == ""                                                             # no default folder: with none, images-only mode accepts no image
