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


def _angle_start_vs_sound(lk, geo):
    """Seconds from sample 0 of the group sound (`geo` copy when corrected, else original master) to the angle's first frame, mapping the angle's sync point onto that file's timeline."""
    rate = float(lk["rate"])
    anch = _anchor(lk)
    if lk.get("drift_ppm") is not None and lk.get("seg"):
        lo, hi = float(lk["seg"][0]), float(lk["seg"][1])
        t_sync = 0.5 * (lo + hi)
        kk = float(lk["drift_ppm"]) * 1e-6
        p_sync = rate * (1.0 + kk) * t_sync + float(lk["a_at_v0"]) - rate * kk * anch
    else:
        t_sync = anch
        p_sync = rate * t_sync + float(lk["a_at_v0"])
    snd_t = ((p_sync - geo["p0"]) / (rate * geo["step"])) if geo is not None else (p_sync / rate)
    return snd_t - t_sync


def start_vs_sound(lk, geo=None):
    """Seconds from sample 0 of the sound (`geo` copy when given, else original recorder file) to the camera clip's first frame, evaluated at the midpoint of the matched overlap:
    where a clip sits against the sound it shares with the other cameras in the stacked Sync+ export. Read before `apply` replaces the link with a corrected copy."""
    return _angle_start_vs_sound(lk, geo)


def _plan_group(g, grate):
    """Plan angle and sound placements for one multicam group `g` when at least one group sound carries `dc_geo`: map every angle's sync point onto the timeline of the sound copy
    the group uses, normalize the earliest angle to sample 0, and widen `dc_geo` when the group span reaches beyond the reference angle's overlap."""
    s_plans = []
    for s_idx, s in enumerate(g.get("sound") or ()):
        skey = (s["ajob"], s["arel"])
        cands = [(a, idx, lk) for a in g.get("angles") or () for idx, lk in enumerate(a["item"]["links"])
                 if not lk.get("piece") and (lk.get("job_id"), lk.get("rel")) == skey]
        if not cands:
            continue
        a_ref, idx_ref, lk_ref = max(cands, key=lambda t: (bool(t[2].get("dc_geo")), float(t[2].get("confidence") or 0),
                                                           float(t[2]["seg"][1]) - float(t[2]["seg"][0]), -t[0]["start_samples"]))
        s_plans.append({"s_idx": s_idx, "s": s, "skey": skey, "a_ref": a_ref, "idx_ref": idx_ref, "lk_ref": lk_ref, "cands": cands})
    if not any(p["lk_ref"].get("dc_geo") is not None for p in s_plans):
        return None
    anchor_key = tuple(g["anchor"]["key"]) if (g.get("anchor") or {}).get("kind") == "recorder" else None
    s_plans.sort(key=lambda p: (
        p["skey"] == anchor_key,
        p["lk_ref"].get("dc_geo") is not None,
        len(p["cands"]),
        float(p["lk_ref"].get("confidence") or 0),
        float(p["lk_ref"]["seg"][1]) - float(p["lk_ref"]["seg"][0]),
        -p["s"]["at_samples"],
    ), reverse=True)
    p0 = s_plans[0]
    geo0 = p0["lk_ref"].get("dc_geo")
    placed_a = {p0["a_ref"]["key"]: p0["a_ref"]["start_samples"] / grate}
    tau0 = placed_a[p0["a_ref"]["key"]] - _angle_start_vs_sound(p0["lk_ref"], geo0)
    placed_s = {p0["s_idx"]: tau0}
    for a, _i, lk in p0["cands"]:
        placed_a.setdefault(a["key"], tau0 + _angle_start_vs_sound(lk, geo0))
    old_a = {a["key"]: a["start_samples"] / grate for a in g["angles"]}
    edge_adj = {a["key"]: [] for a in g["angles"]}
    for a in g["angles"]:
        for ed in a.get("edges") or ():
            wk = tuple(ed["with"])
            if wk in edge_adj:
                edge_adj[a["key"]].append((wk, float(ed["samples"]) / grate, float(ed.get("conf") or 0)))
    progressed = True
    while progressed:
        progressed = False
        for p in s_plans:
            if p["s_idx"] in placed_s:
                continue
            geo_p = p["lk_ref"].get("dc_geo")
            shared = [(a, lk) for a, _i, lk in p["cands"] if a["key"] in placed_a]
            if not shared:
                continue
            a_br, lk_br = max(shared, key=lambda t: (t[0]["key"] == p["a_ref"]["key"], float(t[1].get("confidence") or 0), float(t[1]["seg"][1]) - float(t[1]["seg"][0])))
            tau_p = placed_a[a_br["key"]] - _angle_start_vs_sound(lk_br, geo_p)
            placed_s[p["s_idx"]] = tau_p
            progressed = True
            for a, _i, lk in p["cands"]:
                if a["key"] not in placed_a:
                    placed_a[a["key"]] = tau_p + _angle_start_vs_sound(lk, geo_p)
        if len(placed_a) < len(g["angles"]) and not progressed:
            best_step = None
            for ak in list(placed_a):
                for bk, d_s, conf in edge_adj.get(ak, ()):
                    if bk not in placed_a:
                        cand_step = (conf, ak, bk, placed_a[ak] + d_s)
                        if best_step is None or cand_step[0] > best_step[0]:
                            best_step = cand_step
            if best_step is not None:
                placed_a[best_step[2]] = best_step[3]
                progressed = True
    if len(placed_a) < len(g["angles"]):
        ref_k = min(placed_a, key=lambda k: old_a[k])
        for a in g["angles"]:
            if a["key"] not in placed_a:
                placed_a[a["key"]] = placed_a[ref_k] + (old_a[a["key"]] - old_a[ref_k])
    for p in s_plans:
        if p["s_idx"] not in placed_s:
            placed_s[p["s_idx"]] = placed_a[p["a_ref"]["key"]] - _angle_start_vs_sound(p["lk_ref"], p["lk_ref"].get("dc_geo"))
    raw_starts = {k: int(round(t_s * grate)) for k, t_s in placed_a.items()}
    base_samples = min(raw_starts.values())
    new_starts = {k: st - base_samples for k, st in raw_starts.items()}
    span_s = max(new_starts[a["key"]] / grate + a["item"]["dur"] for a in g["angles"])
    for p in s_plans:
        lk_ref = p["lk_ref"]
        if lk_ref.get("dc_geo") is not None:
            ref_st = new_starts[p["a_ref"]["key"]]
            g_lo = -float(ref_st) / grate
            g_hi = float(span_s) - float(ref_st) / grate
            lo, hi = float(lk_ref["seg"][0]), float(lk_ref["seg"][1])
            if g_lo < lo or g_hi > hi:
                lk_ref["dc_geo"] = geometry({**lk_ref, "seg": [min(lo, g_lo), max(hi, g_hi)]})
    return {"g": g, "s_plans": s_plans, "new_starts": new_starts, "placed_s": placed_s, "base_samples": base_samples, "span_s": span_s}


def apply(days, folder, stem, warns, log=None, groups=None):
    """For every link that carries a plan (set by nle.collect when the option is `correct`): write the corrected copy into `<folder>/<stem> - drift corrected sound/` and make the link point at it.
    Multicam group sound entries and angles in `groups` are placed on the corrected copies' timeline (widened to cover the group span when needed).
    A copy that could not be written leaves the link as it was (the offset of the middle of the take), with a warning. -> [{clip, sound, ppm, frames_over, corrected, file?, why?}] for the result."""
    rows, sub, made = [], os.path.join(folder, _safe(stem) + FOLDER_NAME_SUFFIX), {}
    grate = 48000.0
    items_by_key = {it["key"]: it for v in days.values() for it in v}
    mc_groups = [gp for g in (groups or ()) for gp in (_plan_group(g, grate),) if gp is not None]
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
    for gp in mc_groups:
        g = gp["g"]
        if not any((items_by_key.get(p["a_ref"]["item"]["key"]) or {"links": []})["links"][p["idx_ref"]].get("drift_corrected")
                   for p in gp["s_plans"] if p["a_ref"]["item"]["key"] in items_by_key and p["idx_ref"] < len(items_by_key[p["a_ref"]["item"]["key"]]["links"])):
            continue
        fps_g = float(g["fps"])
        for a in g["angles"]:
            st = gp["new_starts"][a["key"]]
            a["start_samples"] = st
            a["start_frames"] = int(round(st / grate * fps_g))
            if a["item"].get("mc") and a["item"]["mc"].get("gid") == g["gid"]:
                a["item"]["mc"]["offset_frames"] = a["start_frames"]
                a["item"]["mc"]["start_samples"] = st
        g["angles"].sort(key=lambda a: (a["start_samples"], a["key"][0], a["key"][1]))
        g["span_s"] = round(gp["span_s"], 3)
        g["span_frames"] = int(round(g["span_s"] * fps_g))
        for p in gp["s_plans"]:
            s = p["s"]
            it = items_by_key.get(p["a_ref"]["item"]["key"])
            ref_st = gp["new_starts"][p["a_ref"]["key"]]
            if it and p["idx_ref"] < len(it["links"]) and it["links"][p["idx_ref"]].get("drift_corrected"):
                new = it["links"][p["idx_ref"]]
                s.update(path=new["path"], name=new["name"], a_dur=new["a_dur"], a_start_s=new.get("a_start_s"),
                         at_samples=int(ref_st - round(new["a_at_v0"] * grate / float(new["rate"]))), drift_corrected=True)
            else:
                s["at_samples"] = int(round(gp["placed_s"][p["s_idx"]] * grate)) - gp["base_samples"]
    return rows
