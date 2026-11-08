"""Timecode arithmetic for the sound/video sync: frame <-> label <-> real seconds, with the NTSC rates (23.976, 29.97, 59.94) kept exact (24000/1001 ...) and
drop-frame labels (';' before the frames) honoured. Pure functions, no I/O.

A label counts frames at the NOMINAL rate (24, 30, 60); the real time of frame n is n / exact_fps. A BWF time_reference (samples since midnight) from a recorder
jammed to a 23.976 clock counts the same real time, so label -> seconds uses the exact rate and lines up with the audio sample counter."""
from __future__ import annotations
import re

NTSC = {23.976: (24000, 1001), 29.97: (30000, 1001), 47.952: (48000, 1001), 59.94: (60000, 1001), 119.88: (120000, 1001)}


def exact(fps):
    """Real frame rate as a float: 23.976 -> 24000/1001 (23.97602...), 25 -> 25.0."""
    f = float(fps)
    for k, (n, d) in NTSC.items():
        if abs(f - k) < 0.02:
            return n / d
    return f


def nominal(fps):
    return int(round(float(fps)))


def is_ntsc(fps):
    return any(abs(float(fps) - k) < 0.02 for k in NTSC)


def parse(tc):
    """'01:02:03:04' / '01:02:03;04' -> (h, m, s, f, drop). None when it is not a timecode."""
    m = re.fullmatch(r"\s*(\d{1,2})[:;.](\d{2})[:;.](\d{2})([:;.])(\d{2,3})\s*", str(tc or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(5)), m.group(4) == ";"


def label_to_frames(tc, fps, drop=None):
    """Timecode label -> frame count since 00:00:00:00 (drop-frame aware)."""
    p = parse(tc)
    if p is None:
        return None
    h, m, s, f, d = p
    d = d if drop is None else drop
    fr = nominal(fps)
    total = ((h * 60 + m) * 60 + s) * fr + f
    if d and fr in (30, 60):
        k = 2 if fr == 30 else 4
        mins = h * 60 + m
        if f < k and s == 0 and m % 10 != 0:
            return None                      # frames 00..k-1 do not exist at the start of a non-tenth minute in drop-frame
        total -= k * (mins - mins // 10)
    return total


def frames_to_label(n, fps, drop=False):
    n = int(n)
    fr = nominal(fps)
    if drop and fr in (30, 60):
        k = 2 if fr == 30 else 4
        per10 = fr * 600 - 9 * k
        per1 = fr * 60 - k
        d, r = divmod(n, per10)
        n += 9 * k * d + (k * ((r - k) // per1) if r >= k else 0)
    f = n % fr
    t = n // fr
    sep = ";" if drop and fr in (30, 60) else ":"
    return "%02d:%02d:%02d%s%02d" % ((t // 3600) % 24, (t // 60) % 60, t % 60, sep, f)


def label_to_seconds(tc, fps, drop=None):
    n = label_to_frames(tc, fps, drop)
    return None if n is None else n / exact(fps)


def seconds_to_label(sec, fps, drop=False):
    return frames_to_label(int(round(float(sec) * exact(fps))), fps, drop)


def is_drop(tc):
    p = parse(tc)
    return bool(p and p[4])
