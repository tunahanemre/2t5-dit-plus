"""Which card a roll was copied from (the director, 2026-11-09: which card it was copied from, its name, brand and serial number).

One record per job, taken when the job is created (so a later re-read, or another reader, cannot change history):
  volume name, brand (maker), model (media name), serial + serial_kind, volume UUID, capacity, filesystem.
serial_kind says where the serial came from: "reader" (the USB serial `ioreg` returns belongs to the reader or adapter, NOT necessarily the card), "card" (read from the card's own interface;
nothing reads that today) or "none". A reader serial is never shown as the card's own. No SMART, no health: drive_detect also parses smart_status and this module never asks for it.
The record is shown in the app and the reports, goes into the MHL comment, and is written once per roll folder as `<roll folder>-CARDINFO.json` before the MHL is sealed (so the MHL covers it)."""
from __future__ import annotations
import json, os, plistlib, time, logging
from . import db, config

log = logging.getLogger("dit.cardinfo")
FIELDS = ("volume_name", "brand", "model", "serial", "serial_kind", "volume_uuid", "capacity", "filesystem")


def parse_vendor(plist_bytes):
    """BSD whole-disk name -> USB vendor name, from `ioreg -a -r -c IOUSBHostDevice -l` (the same walk as drive_detect.parse_ioreg_usb, which stays a verbatim copy)."""
    out = {}
    try:
        data = plistlib.loads(plist_bytes) if plist_bytes else []
    except Exception:
        return out
    if isinstance(data, dict):
        data = [data]

    def walk(node, vendor):
        if not isinstance(node, dict):
            return
        vendor = node.get("USB Vendor Name") or node.get("kUSBVendorString") or vendor
        if node.get("IOObjectClass") == "IOMedia" and node.get("Whole") and node.get("BSD Name"):
            out[node["BSD Name"]] = (vendor or "").strip() or None
        for child in node.get("IORegistryEntryChildren", []) or []:
            walk(child, vendor)
    for top in data:
        walk(top, None)
    return out


def vendor_of(whole_disk):
    if not whole_disk or os.environ.get("DIT_NO_IOREG") == "1":
        return None
    try:
        from . import drive_detect
        return parse_vendor(drive_detect._run(["ioreg", "-a", "-r", "-c", "IOUSBHostDevice", "-l"], timeout=10)).get(whole_disk)
    except Exception:
        return None


def snapshot(v, card_row=None):
    """The card record from the probed volume `v` (volumes.probe). A hand-registered card row fills what the volume does not tell."""
    v = v or {}
    serial = v.get("hw_serial") or None
    rec = {"volume_name": v.get("volume_name") or v.get("name"), "brand": (card_row or {}).get("brand") or vendor_of(v.get("whole_disk")),
           "model": (card_row or {}).get("model") or v.get("model"), "serial": serial, "serial_kind": "reader" if serial else "none",
           "volume_uuid": v.get("volume_uuid"), "capacity": v.get("capacity"), "filesystem": v.get("fs")}
    if not serial and (card_row or {}).get("serial"):
        rec["serial"], rec["serial_kind"] = card_row["serial"], "reader"       # a registered card serial came from a reader too (the roster stores what the reader reported)
    return rec


def for_job(job):
    try:
        return json.loads(job.get("card_json") or "{}")
    except ValueError:
        return {}


def line(rec):
    """One short line for the offload row: 'Card: NAME · brand model · Reader serial S'."""
    if not rec:
        return ""
    bm = " ".join(x for x in (rec.get("brand"), rec.get("model")) if x)
    parts = [rec.get("volume_name") or "", bm]
    if rec.get("serial"):
        parts.append(("Reader serial " if rec.get("serial_kind") == "reader" else "Serial ") + str(rec["serial"]))
    else:
        parts.append("No serial could be read from this card or its reader.")
    return "Card: " + " · ".join(p for p in parts if p)


def mhl_comment(job, rec):
    """The creator comment of the MHL generation: the old text plus the card (one line)."""
    base = "2T5 DIT+ job %d card %s" % (job["id"], job.get("card_label") or job["source_name"])
    if not rec:
        return base
    bits = ["volume %s" % (rec.get("volume_name") or "")]
    if rec.get("brand") or rec.get("model"):
        bits.append("%s %s" % (rec.get("brand") or "", rec.get("model") or ""))
    if rec.get("serial"):
        bits.append("%s serial %s" % (rec.get("serial_kind") or "reader", rec["serial"]))
    if rec.get("volume_uuid"):
        bits.append("uuid %s" % rec["volume_uuid"])
    return (base + " | " + ", ".join(b.strip() for b in bits if b.strip())).replace("\n", " ")[:500]


def file_name(rel_dir):
    return os.path.basename(rel_dir.rstrip("/")) + "-CARDINFO.json"


def write_file(root, rel_dir, job, role):
    """Write the roll's card-info file at the root of the roll folder on a BACKUP drive (never a card). -> absolute path. Done once per roll: an existing file is kept."""
    rec = for_job(job)
    cam = db.one("SELECT label, slug FROM camera WHERE id=?", (job.get("camera_id"),)) if job.get("camera_id") else None
    path = os.path.join(root, rel_dir, file_name(rel_dir))
    if os.path.exists(path):
        return path
    body = {"format": "2T5 DIT+ card info 1", "card": {k: rec.get(k) for k in FIELDS}, "camera": (cam or {}).get("label"), "camera_slug": (cam or {}).get("slug") or job.get("cam_slug"),
            "day": job.get("day_n"), "date": job.get("day_date"), "roll": job.get("roll_no"), "kind": job.get("kind"), "job_id": job["id"],
            "read_at": job.get("created") or db.now(), "note": "serial_kind 'reader' means the USB serial of the card reader or adapter, not necessarily the card's own."}
    tmp = path + ".partial"
    with open(tmp, "w") as f:
        json.dump(body, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.rename(tmp, path)
    return path
