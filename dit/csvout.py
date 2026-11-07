"""CSV export with the options a spreadsheet user needs: separator (automatic follows the Mac's region), timecodes kept as text, every value quoted,
ISO dates with the time zone, raw seconds and bytes. Our own writer; the layout (columns) comes from a report layout."""
from __future__ import annotations
import datetime, locale
from . import columns, reports2, db

DEFAULTS = {"sep": "auto", "tc_as_string": True, "quote": "all", "iso_dates": True, "raw_numbers": True}
DATE_COLS = {"Registration date", "Shooting date"}


def resolve_sep(sep):
    """auto: a region that writes decimals with a comma (most of Europe) uses ';' in spreadsheets, others use ','."""
    if sep in (",", ";"):
        return sep
    if sep in ("tab", "\t"):
        return "\t"
    try:
        dp = locale.localeconv().get("decimal_point") or "."
    except Exception:
        dp = "."
    return ";" if dp == "," else ","


def iso(s):
    """'2026-11-07T13:21:38' / '...Z' / '...+03:00' -> '2026-11-07 13:21:38 +0300'. A stamp without a zone is the Mac's local time."""
    if not s:
        return ""
    try:
        d = datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return str(s)
    if d.tzinfo is None:
        d = d.astimezone()                                  # naive = local time of this Mac
    return d.strftime("%Y-%m-%d %H:%M:%S %z")


def clip_rows(job_id, layout="Standard", opts=None):
    """-> (columns, rows) of RAW values for a job's clips: durations in seconds, sizes in bytes, ISO dates (per options)."""
    o = {**DEFAULTS, **(opts or {})}
    j, dests, clips = reports2._clip_info(job_id, opts)
    roles = [d["role"] for d in dests if d["state"] == "complete"]
    cols = reports2.layouts().get(layout) or reports2.LAYOUTS["Standard"]
    rows = []
    for c in clips:
        r = []
        for k in cols:
            if o["raw_numbers"] and k == "Duration":
                v = c["tech"].get("duration")
                v = "" if v is None else v
            elif o["raw_numbers"] and k == "Size":
                v = c["size"]
            else:
                v = columns.COLS.get(k, lambda c_, r_: "")(c, roles)
            if o["iso_dates"] and k in DATE_COLS:
                v = iso(v)
            r.append(v)
        rows.append(r)
    return cols, rows


def _q(v, sep, force):
    s_ = "" if v is None else str(v)
    if force or any(ch in s_ for ch in (sep, '"', "\n", "\r")):
        return '"%s"' % s_.replace('"', '""')
    return s_


def render(cols, rows, opts=None):
    """Header row plain; values quoted per `quote` ('all' or 'minimal'). With tc_as_string a timecode cell is always quoted so a spreadsheet keeps it as text."""
    o = {**DEFAULTS, **(opts or {})}
    sep = resolve_sep(o["sep"])
    tcs = {i for i, k in enumerate(cols) if k in columns.TIMECODE_COLS}
    out = [sep.join(_q(c, sep, False) for c in cols)]
    for r in rows:
        out.append(sep.join(_q(v, sep, o["quote"] == "all" or (o["tc_as_string"] and i in tcs and v not in ("", None))) for i, v in enumerate(r)))
    return ("\n".join(out) + "\n").encode("utf-8")
