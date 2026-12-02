"""Drift correction for the Sync+ export ("plural eyes does that, drift correction").

A camera and a recorder run on two clocks that differ by a few hundred ppm (BREK: 400-570 ppm, 3 frames over one 288 s song). One offset per clip is right at one moment of the take and
wrong everywhere else. The waveform match measures the straight line `offset(t) = a_at_v0 + k (t - anchor_s)` (k in samples per camera second, `drift_ppm` = k / rate * 1e6). This module
turns that line into a corrected COPY of the recorder's sound: the copy is resampled onto the camera's clock, so the camera and the copy stay together over the whole overlap with ONE
constant offset, which is what every editing format can carry. The recorder file is only read; the copy is a new file in the export's own folder.

Master sample played at camera time t:  P(t) = (rate + k) t + a_at_v0 - k anchor_s.  Output sample n (camera time n / rate) is the master read at P(n / rate), by a windowed-sinc
(Kaiser) interpolation, 32 taps, 2048 phases: the error is far below a millisecond and the audio stays in the recorder's channel layout, rate and bit depth."""
from __future__ import annotations
import math, os, re, subprocess
try:
    import numpy as np
    HAVE_NP = True
except Exception:                                   # pragma: no cover - numpy is a hard requirement of the sync code anyway
    np = None
    HAVE_NP = False
from . import meta, power, soundqc

THRESHOLD_FRAMES = 0.3          # a take that slips less than this over its overlap is left alone (a copy would only cost disk)
PAD_S = 1.0                     # the copy reaches this far beyond the overlap on each side, so a trim in the editor still has sound
TAPS, PHASES, BETA, CUT = 32, 2048, 9.0, 0.97
FOLDER_NAME_SUFFIX = " - drift corrected sound"
MARKER = ".2t5-sync-plus-output"
_KERNEL = []


def _anchor(lk):
    a = lk.get("anchor_s")
    if a is None:
        a = lk.get("window_start_s")                 # the offset of a link without a mid-take anchor was measured at its first stretch
    return float(a or 0.0)


def drift_over(lk, fps):
    """-> (ppm, frames the offset moves over the clip's overlap) or (None, None) when no drift was measured."""
    ppm = lk.get("drift_ppm")
    seg = lk.get("seg")
    if ppm is None or not seg:
        return None, None
    return float(ppm), float(ppm) * 1e-6 * (float(seg[1]) - float(seg[0])) * float(fps)


def plan(lk, fps):
    """The correction for one link or None. Never for a hand-set / locked / camera-wav pair (nothing was measured), never for a drift under THRESHOLD_FRAMES."""
    if lk.get("locked") or str(lk.get("method") or "").startswith("camera-wav") or lk.get("no_evidence") or lk.get("piece"):
        return None
    ppm, fr = drift_over(lk, fps)
    if ppm is None or abs(fr) < THRESHOLD_FRAMES or not lk.get("rate") or not lk.get("a_dur"):
        return None
    return geometry(lk)


def geometry(lk):
    """{n0, n_out, p0, step, ppm, anchor_s}: the copy starts at camera sample n0 (camera time n0 / rate, may be negative) and holds n_out samples; output sample j is the master read at p0 + j * step."""
    rate = float(lk["rate"])
    kk = float(lk["drift_ppm"]) * 1e-6
    k = kk * rate
    anchor = _anchor(lk)
    a = float(lk["a_at_v0"])
    lo, hi = float(lk["seg"][0]), float(lk["seg"][1])
    nm = float(lk["a_dur"]) * rate                                     # the master's length in samples
    t_lo = (0.0 - a + k * anchor) / (rate + k)                          # camera time at which the master starts / ends
    t_hi = (nm - a + k * anchor) / (rate + k)
    t0, t1 = max(lo - PAD_S, t_lo), min(hi + PAD_S, t_hi)
    n0 = int(np.ceil(t0 * rate))
    n1 = int(np.floor(t1 * rate))
    n_out = max(0, n1 - n0)
    p0 = (rate + k) * (n0 / rate) + a - k * anchor
    return {"n0": n0, "n_out": n_out, "p0": p0, "step": 1.0 + kk, "ppm": float(lk["drift_ppm"]), "anchor_s": anchor}


def corrected_link(lk, geo, a_start_s=None):
    """The link as it reads for the copy: the copy's first sample sits at camera sample n0, so the offset is -n0 and it is a constant. The copy's timecode label follows the master's."""
    rate = float(lk["rate"])
    lo = max(float(lk["seg"][0]), geo["n0"] / rate)
    hi = min(float(lk["seg"][1]), (geo["n0"] + geo["n_out"]) / rate)
    seg = [round(lo, 6), round(max(lo, hi), 6)] if hi > lo else list(lk["seg"])
    out = {**lk, "seg": seg, "a_at_v0": -int(geo["n0"]), "offset_frames": round(-geo["n0"] / rate * float(lk.get("fps") or 25), 3), "a_dur": geo["n_out"] / rate,
           "drift_corrected": True, "drift_flag": False, "drift_samples": 0, "drift_frames": 0.0, "drift_ppm_removed": geo["ppm"]}
    if a_start_s is not None:
        out["a_start_s"] = float(a_start_s)
    elif lk.get("a_start_s") is not None:
        out["a_start_s"] = float(lk["a_start_s"]) + max(0.0, geo["p0"]) / rate
    return out


# ------------------------------------------------------------------------------------------------------------------ the resampler
def kernel():
    """-> (PHASES + 1, TAPS) float32: row p holds the weights of taps -15..16 for a fractional position p / PHASES, summing to 1."""
    if _KERNEL:
        return _KERNEL[0]
    half = TAPS // 2
    frac = (np.arange(PHASES + 1) / float(PHASES))[:, None]
    m = (np.arange(TAPS) - (half - 1))[None, :]
    x = m - frac                                                      # distance of each tap from the wanted position
    w = np.i0(BETA * np.sqrt(np.clip(1.0 - (x / half) ** 2, 0.0, 1.0))) / np.i0(BETA)
    h = CUT * np.sinc(CUT * x) * w
    h /= h.sum(axis=1, keepdims=True)
    _KERNEL.append(h.astype(np.float32))
    return _KERNEL[0]


def resample(buf, buf0, pos):
    """buf: (n, ch) float32 starting at input sample index `buf0`; pos: float64 array of input positions. -> (len(pos), ch) float32. Positions the buffer does not cover read as silence."""
    h = kernel()
    half = TAPS // 2
    base = np.floor(pos).astype(np.int64)
    ph = np.rint((pos - base) * PHASES).astype(np.int64)
    carry = ph >= PHASES
    base = base + carry
    ph = np.where(carry, 0, ph)
    idx = (base - buf0)[:, None] + (np.arange(TAPS) - (half - 1))[None, :]
    ok = (idx >= 0) & (idx < len(buf))
    g = buf[np.clip(idx, 0, max(0, len(buf) - 1))]                   # (n, TAPS, ch)
    g = g * ok[:, :, None]
    return np.einsum("nt,ntc->nc", h[ph], g, optimize=True).astype(np.float32)


def _reader(ff, path, rate, ch, start_sample):
    cmd = [ff, "-v", "error", "-nostdin"]
    if start_sample > 0:
        cmd += ["-ss", "%.6f" % (start_sample / float(rate))]
    cmd += ["-i", path, "-vn", "-sn", "-dn", "-map", "0:a:0?", "-ac", str(ch), "-ar", str(int(rate)), "-f", "f32le", "-"]
    return subprocess.Popen(power.bg(cmd), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def render(src, lk, geo, out_path, chunk=1 << 17, tc_samples=None):
    """Write the corrected copy of `src` to `out_path` (a new file; ffmpeg -n never overwrites). -> (ok, why)."""
    ff = meta.tool("ffmpeg")
    if not ff or not HAVE_NP:
        return False, "ffmpeg or numpy is missing"
    rate, ch = int(lk["rate"]), max(1, int(lk.get("channels") or 1))
    bits = int(lk.get("bits") or 24)
    codec = "pcm_s16le" if bits <= 16 else "pcm_s24le"
    n_out = geo["n_out"]
    if n_out < 1:
        return False, "nothing of the sound lies inside the take"
    skip = soundqc.coded_skip(src) if soundqc.is_coded_name(src) else 0      # the match read a coded master (mp3, aac) with its decoder delay dropped: the same samples here
    geo = {**geo, "p0": geo["p0"] + skip}
    first = int(np.floor(geo["p0"])) - TAPS
    start = max(0, first)
    bext = ["-write_bext", "1", "-metadata", "time_reference=%d" % max(0, int(tc_samples))] if tc_samples is not None else []
    rd = _reader(ff, src, rate, ch, start)
    wr = subprocess.Popen(power.bg([ff, "-v", "error", "-nostdin", "-n", "-f", "f32le", "-ar", str(rate), "-ac", str(ch), "-i", "-", "-c:a", codec, *bext, "-rf64", "auto", out_path]),
                          stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    buf = np.zeros((0, ch), np.float32)
    buf0 = start
    eof, rem = False, b""
    chunk = max(1 << 14, min(chunk, (1 << 18) // ch))
    try:
        j = 0
        while j < n_out:
            m = min(chunk, n_out - j)
            pos = geo["p0"] + (np.arange(j, j + m, dtype=np.float64)) * geo["step"]
            need_hi = int(np.floor(pos[-1])) + TAPS
            while not eof and buf0 + len(buf) <= need_hi:             # read until the buffer covers the last tap of this block
                raw = rd.stdout.read(1 << 20)
                if not raw:
                    eof = True
                    break
                raw = rem + raw
                cut = len(raw) // (4 * ch) * (4 * ch)                 # whole frames only; the rest waits for the next read
                rem = raw[cut:]
                if cut:
                    buf = np.concatenate([buf, np.frombuffer(raw[:cut], "<f4").astype(np.float32).reshape(-1, ch)])
            out = resample(buf, buf0, pos)
            wr.stdin.write(np.clip(out, -1.0, 1.0).astype("<f4").tobytes())
            drop = int(np.floor(pos[-1])) - TAPS - buf0               # samples before the next block's first tap are never needed again
            if drop > 0:
                buf, buf0 = buf[drop:], buf0 + drop
            j += m
        wr.stdin.close()
        rc = wr.wait(timeout=600)
        rd.stdout.close()
        rd.wait(timeout=60)
    except Exception as e:                                            # a broken pipe, a full disk, a killed child
        for p in (rd, wr):
            try:
                p.kill()
            except Exception:
                pass
        return False, "%s: %s" % (type(e).__name__, e)
    return (rc == 0 and os.path.exists(out_path)), "" if rc == 0 else "ffmpeg could not write the copy"


# ------------------------------------------------------------------------------------------------------------------ the export step
def _safe(s):
    return re.sub(r"[^\w .,()+-]+", "_", str(s)).strip(" .") or "sound"


def _free(folder, name):
    stem, ext = os.path.splitext(name)
    k, p = 1, os.path.join(folder, name)
    while os.path.exists(p):
        k += 1
        p = os.path.join(folder, "%s-%d%s" % (stem, k, ext))
    return p


def apply(days, folder, stem, warns, log=None, groups=None):
    """For every link that carries a plan (set by nle.collect when the option is `correct`): write the corrected copy into `<folder>/<stem> - drift corrected sound/` and make the link point at it.
    Multicam group sound entries in `groups` are pointed at the same corrected copies (widened to cover the group span when needed).
    A copy that could not be written leaves the link as it was (the offset of the middle of the take), with a warning. -> [{clip, sound, ppm, frames_over, corrected, file?, why?}] for the result."""
    rows, sub, made = [], os.path.join(folder, _safe(stem) + FOLDER_NAME_SUFFIX), {}
    grate = 48000.0
    items_by_key = {it["key"]: it for v in days.values() for it in v}
    mc_targets = []
    for g in groups or ():
        for s in g.get("sound") or ():
            cands = [(a, idx, lk) for a in g.get("angles") or () for idx, lk in enumerate(a["item"]["links"])
                     if not lk.get("piece") and (lk.get("job_id"), lk.get("rel")) == (s["ajob"], s["arel"])]
            if not cands:
                continue
            a, idx, lk = max(cands, key=lambda t: (bool(t[2].get("dc_geo")), float(t[2].get("confidence") or 0),
                                                   float(t[2]["seg"][1]) - float(t[2]["seg"][0]), -t[0]["start_samples"]))
            if lk.get("dc_geo") is not None:
                g_lo = -float(a["start_samples"]) / grate
                g_hi = float(g["span_s"]) - float(a["start_samples"]) / grate
                lo, hi = float(lk["seg"][0]), float(lk["seg"][1])
                if g_lo < lo or g_hi > hi:
                    lk["dc_geo"] = geometry({**lk, "seg": [min(lo, g_lo), max(hi, g_hi)]})
                mc_targets.append((s, a["item"]["key"], idx, a["start_samples"]))
    syn_cursor = 3600.0                                                        # 01:00:00:00 base for untimed or negative-TC links so every copy has a valid BWF timecode
    for v in days.values():
        for it in v:
            planned = [(i, lk, lk["dc_geo"]) for i, lk in enumerate(it["links"]) if not lk.get("piece") and lk.get("dc_geo") is not None]
            need_syn = any(lk.get("a_start_s") is None or (float(lk["a_start_s"]) + (max(0.0, g_["p0"]) - g_["n0"]) / float(lk["rate"])) < 0.0 for _, lk, g_ in planned)
            v0_tc_s = None
            if planned and need_syn:
                min_off = min(g_["n0"] / float(lk["rate"]) for _, lk, g_ in planned)
                max_end = max((g_["n0"] + g_["n_out"]) / float(lk["rate"]) for _, lk, g_ in planned)
                v0_tc_s = math.ceil(max(syn_cursor, -min_off + 60.0) / 60.0) * 60.0
                syn_cursor = (math.ceil((v0_tc_s + max(float(it.get("dur") or 0.0), max_end) + 60.0) / 60.0) * 60.0)
                if syn_cursor >= 82800.0:
                    syn_cursor = 3600.0
            for i, lk in enumerate(it["links"]):
                if lk.get("piece"):
                    continue
                ppm, fr = drift_over(lk, it["fps"])
                if ppm is None:
                    continue
                row = {"clip": it["file"], "sound": lk.get("name"), "ppm": round(ppm, 1), "frames_over": round(fr, 2), "corrected": False}
                geo = lk.pop("dc_geo", None)
                src = lk.get("dc_src")
                if geo is None:
                    row["why"] = "off" if lk.get("dc_off") else ("under %.1f frame" % THRESHOLD_FRAMES)
                    rows.append(row)
                    continue
                rate = float(lk["rate"])
                if v0_tc_s is not None:
                    copy_start_s = v0_tc_s + geo["n0"] / rate
                else:
                    copy_start_s = float(lk["a_start_s"]) + max(0.0, geo["p0"]) / rate
                tc_samples = max(0, int(round(copy_start_s * rate)))
                key = (src, round(geo["ppm"], 3), geo["n0"], geo["n_out"], tc_samples)
                if key not in made:
                    if not os.path.isdir(sub):
                        os.makedirs(sub, exist_ok=True)
                        mk = os.path.join(sub, MARKER)
                        if not os.path.exists(mk):
                            with open(mk, "w") as f:
                                f.write("2T5 SYNC+ export folder\n")
                    nm = "%s dc %s.wav" % (_safe(os.path.splitext(lk.get("name") or "sound")[0]), _safe(os.path.splitext(it["file"])[0]))
                    p = _free(sub, nm)
                    ok, why = render(src, lk, geo, p, tc_samples=tc_samples)
                    made[key] = (p, None if ok else why)
                p, why = made[key]
                if why:
                    row["why"] = why
                    warns.append("Drift copy of %s for %s could not be written (%s): it is placed by the middle of the take." % (lk.get("name"), it["file"], why))
                else:
                    new = corrected_link(lk, geo, a_start_s=tc_samples / rate)
                    new.update(path=p, name=os.path.basename(p), dc_src=src, dc_synthetic_tc=(v0_tc_s is not None))
                    it["links"][i] = new
                    row.update(corrected=True, file=p)
                rows.append(row)
    for s, vkey, idx, start_samples in mc_targets:
        it = items_by_key.get(vkey)
        if not it or idx >= len(it["links"]):
            continue
        new = it["links"][idx]
        if new.get("drift_corrected"):
            s.update(path=new["path"], name=new["name"], a_dur=new["a_dur"], a_start_s=new.get("a_start_s"),
                     at_samples=int(start_samples - round(new["a_at_v0"] * grate / float(new["rate"]))), drift_corrected=True)
    return rows
