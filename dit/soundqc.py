"""Sound clips, the same care video gets: decoded samples (numpy), per-track peak / RMS / LUFS, QC chips (clipping, dead track, sample rate, truncated, timecode),
a waveform picture for the clip thumbnail and a browser-playable preview (mix or one track). Scripted, free, offline: numpy + ffmpeg. numpy missing = the numeric
checks say so and the rest (header facts, TC, truncation) still work."""
from __future__ import annotations
import hashlib, math, os, re, subprocess
from . import meta, power

try:
    import numpy as np
except ImportError:                                          # the wheel is optional at run time; every caller checks HAVE_NP
    np = None
HAVE_NP = np is not None
CLIP_DB = -0.1
DEAD_DB = -80.0
CLIP_MIN_SAMPLES = 4       # one stray full-scale sample is a warning; this many or more is "Clipping"
BLOCK = 1 << 20


def db_of(x):
    return round(20 * math.log10(x), 2) if x and x > 1e-9 else -120.0


MAX_DECODE_BYTES = 2 * 1024 ** 3     # the most float32 a whole-file decode may hold in memory: 5 hours of 16 kHz mono is 1.1 GB, a 3 hour 48 kHz mono recording fits. Beyond it the file is refused (decode_coded) or cut at it (decode_ffmpeg)
READ_CAP = 128 * 1024 ** 2           # the most raw bytes read_block takes in one call (about 4 minutes of 256 channels at 24 bit / 48 kHz)
MAX_RATE = 384000                   # the highest sample rate a decode is asked for, whatever a file header claims


CODED_EXT = {".mp3", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".caf"}            # sound files that are not RIFF waves: ffmpeg decodes them, bwf.py cannot read them


def is_coded_name(rel):
    return os.path.splitext(rel)[1].lower() in CODED_EXT


def coded_skip(path):
    """Samples ffmpeg's decode of this file starts AFTER the first sample of the sound the maker meant (a decoder / encoder delay that no tag tells ffmpeg about): measured against the
    source wave on 2026-11-29 with ffmpeg 9.0.2. An mp3 with the encoder's Xing / Info tag (LAME writes it) decodes exactly; an mp3 WITHOUT it starts 1105 samples late (576 encoder +
    529 decoder delay); a raw ADTS .aac starts 1024 late; an mp4 / m4a (edit list), flac, aiff and caf decode exactly. -> samples to drop from the front of the decode."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".aac":
        return 1024
    if ext == ".mp3":
        try:
            with open(path, "rb") as f:
                head = f.read(10)
                skip = 0
                if head[:3] == b"ID3":
                    skip = 10 + ((head[6] & 0x7F) << 21 | (head[7] & 0x7F) << 14 | (head[8] & 0x7F) << 7 | (head[9] & 0x7F))
                f.seek(skip)
                blk = f.read(1024)
        except OSError:
            return 0
        i = next((k for k in range(len(blk) - 1) if blk[k] == 0xFF and (blk[k + 1] & 0xE0) == 0xE0), None)       # the first frame header; the encoder's tag sits in the first frame's side info
        return 0 if (i is not None and (b"Xing" in blk[i:i + 64] or b"Info" in blk[i:i + 64])) else 1105
    return 0


def decode_coded(path, timeout=900):
    """A whole mp3 / m4a / aac / flac / aiff / caf as float32 [frames, 1 or 2] at ITS OWN sample rate, the decoder delay dropped (coded_skip) -> (array, rate) or None. More than two
    channels are mixed to two. A master is minutes long: 10 min of stereo at 48 kHz is 230 MB, so callers cache the result and keep only a couple of files."""
    ff, fp = meta.tool("ffmpeg"), meta.tool("ffprobe")
    if not ff or not fp or not HAVE_NP:
        return None
    try:
        pr = subprocess.run(power.bg([fp, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels:format=duration", "-of", "csv=p=0", path]), capture_output=True, timeout=60)
        lines = pr.stdout.decode().strip().splitlines()
        rate, ch = [int(x) for x in lines[0].strip().split(",")[:2]]
    except (ValueError, IndexError, subprocess.TimeoutExpired, OSError):
        return None
    if not 1 <= rate <= MAX_RATE or ch < 1:
        return None                                              # a header that claims an absurd sample rate is not decoded
    ch = 1 if ch <= 1 else 2
    try:
        dur = float(lines[1].strip()) if len(lines) > 1 else None
    except ValueError:
        dur = None                                               # "N/A": the decode below is capped instead
    cap_s = MAX_DECODE_BYTES / (4.0 * rate * ch)
    if dur is not None and dur > cap_s:
        return None                                              # a file that says it is longer than the budget is refused, not decoded (a 51 KB flac can declare hours: ~450x its size)
    try:
        r = subprocess.run(power.bg([ff, "-v", "error", "-nostdin", "-i", path, "-vn", "-map", "0:a:0", "-ac", str(ch), "-ar", str(rate), "-t", "%.3f" % (cap_s + 1.0), "-f", "f32le", "-"]), capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0 or len(r.stdout) < 4 * ch or len(r.stdout) > MAX_DECODE_BYTES:
        return None                                              # (a duration that was not declared and ran past the budget ends here)
    x = np.frombuffer(memoryview(r.stdout)[:len(r.stdout) // (4 * ch) * 4 * ch], "<f4").reshape(-1, ch)      # a view of the one decoded buffer: no slice copy
    return x[coded_skip(path):].astype(np.float32, copy=False), rate                                    # float32 already (little-endian host): no second copy


def is_sound_name(rel):
    return os.path.splitext(rel)[1].lower() in (".wav", ".bwf", ".w64", ".aif", ".aiff", ".flac", ".mp3", ".m4a", ".aac")


def read_block(path, info, start, count):
    """float32 array [n, channels] for frames start..start+count of an uncompressed WAV (16/24/32 bit int or 32/64 float). None when not decodable here."""
    if not HAVE_NP or not info or not info.get("ok"):
        return None
    fm = info["format"]
    ch, bits, tag = fm["channels"], fm["bits"], fm["tag"]
    ba = fm["block"] or ch * bits // 8
    if not 1 <= ch <= 256 or ba < 1:
        return None
    count = max(0, min(count, info["frames"] - start, READ_CAP // ba))           # a wide file never multiplies one read beyond the cap (every caller loops on what it got)
    if count == 0:
        return np.zeros((0, ch), np.float32)
    with open(path, "rb") as f:
        f.seek(info["data_offset"] + start * ba)
        raw = f.read(count * ba)
    n = len(raw) // ba
    raw = raw[:n * ba]
    if tag == 3 and bits == 32:
        return np.frombuffer(raw, "<f4").reshape(n, ch).astype(np.float32)
    if tag == 3 and bits == 64:
        return np.frombuffer(raw, "<f8").reshape(n, ch).astype(np.float32)
    if tag != 1:
        return None
    if bits == 16:
        return np.frombuffer(raw, "<i2").reshape(n, ch).astype(np.float32) / 32768.0
    if bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(n, ch, 3).astype(np.int32)
        v = (b[:, :, 2] << 24) | (b[:, :, 1] << 16) | (b[:, :, 0] << 8)
        return (v >> 8).astype(np.float32) / 8388608.0
    if bits == 32:
        return np.frombuffer(raw, "<i4").reshape(n, ch).astype(np.float32) / 2147483648.0
    return None


# Reading a camera file for its SOUND only (2T5 Sync+ never needs the picture): the picture, subtitle and data streams are dropped (-vn -sn -dn), so the demuxer skips them, and the
# input is read in 4 KB pieces. An MP4 / MOV that interleaves its audio in small pieces (an Insta360 .insv: one piece per frame) is otherwise read 32 KB per piece, 8 times the audio
# it holds (measured 2026-11-29: 20 s of an .insv = 21.8 MB read, 4.5 MB with this; the decoded samples are the same). For the video containers whose stream facts sit in the
# header (mov / mp4 family) the stream probe stops after 32 KB instead of reading a whole picture frame or two (about 5 MB of a ProRes clip) for nothing.
import contextlib, plistlib, threading
_DRIVES: dict = {}                                  # st_dev -> {"key": whole-disk name or st_dev, "ssd": True / False / None}
_SLOTS: dict = {}                                   # drive key -> Semaphore
_dlock = threading.Lock()
SSD_PARALLEL = int(os.environ.get("DIT_SSD_READERS", "3"))   # readers at once on a solid-state drive; a spinning or unknown drive gets ONE


def drive_of(path):
    """-> {key, ssd} of the physical drive that holds `path`: the whole-disk device (disk4 for /dev/disk4s2), so two volumes of one disk count as one drive. ssd is None when the system
    does not say (many USB drives): such a drive is treated as spinning."""
    try:
        dev = os.stat(path).st_dev
    except OSError:
        return {"key": "?", "ssd": None}
    with _dlock:
        if dev in _DRIVES:
            return _DRIVES[dev]
    info = {"key": "dev%d" % dev, "ssd": None}
    try:                                                         # the volume's block device (/dev/disk4s2 has this st_rdev): its whole disk is disk4
        import glob, re
        for nd in glob.glob("/dev/disk*"):
            if os.stat(nd).st_rdev == dev:
                m = re.match(r"/dev/(disk\d+)", nd)
                if m:
                    info["key"] = m.group(1)
                    break
    except OSError:
        pass
    if not os.environ.get("PYTEST_CURRENT_TEST"):               # solid state or not, as the system says (a USB drive often says nothing: None = treated as spinning)
        try:
            r = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", info["key"] if info["key"].startswith("disk") else path], capture_output=True, timeout=8)
            d = plistlib.loads(r.stdout) if r.returncode == 0 else {}
            if isinstance(d.get("SolidState"), bool):
                info["ssd"] = d["SolidState"]
        except Exception:
            pass
    with _dlock:
        _DRIVES[dev] = info
    return info


@contextlib.contextmanager
def drive_slot(path):
    """Audio reads from ONE physical drive run one at a time (a spinning drive asked for several files at once seeks back and forth and reads a few MB/s); different drives, and a
    solid-state one up to SSD_PARALLEL, run in parallel."""
    d = drive_of(path)
    with _dlock:
        sem = _SLOTS.setdefault(d["key"], threading.Semaphore(SSD_PARALLEL if d["ssd"] else 1))
    with sem:
        yield d


def read_blocksize(path):
    """Bytes per read for the audio of a camera file. 4 KB where reads are cheap to scatter (solid state), SPIN_BLOCK on a spinning or unknown drive. DIT_AUDIO_BLOCKSIZE overrides (measurement)."""
    env = os.environ.get("DIT_AUDIO_BLOCKSIZE")
    if env:
        return int(env)
    return 4096 if drive_of(path)["ssd"] else SPIN_BLOCK.get(os.path.splitext(path)[1].lower(), SPIN_BLOCK_DEFAULT)


SPIN_BLOCK = {}                                       # per container, from measurement on a spinning drive (see the read-order report); empty = the default
SPIN_BLOCK_DEFAULT = 4096
AUDIO_ONLY_IN = ["-blocksize", "4096"]              # kept for callers that name it; _ff_cmd asks read_blocksize()
LEAN_PROBE_IN = ["-probesize", "32768", "-analyzeduration", "0"]
LEAN_PROBE_EXT = {".mov", ".mp4", ".m4v", ".insv", ".braw", ".360", ".glv", ".lrv"}


def _ff_cmd(ff, path, rate, mono, start, dur, tracks):
    """The ffmpeg command line for decoding a camera's audio to raw float32. `tracks` > 1: a file with that many separate MONO audio streams (an ARRIRAW MXF carries 5): all of them are
    summed into one mono signal (amix, no normalisation) instead of reading only the first."""
    cmd = [ff, "-v", "error", "-nostdin"]
    if start:
        cmd += ["-ss", "%.4f" % start]
    if dur:
        cmd += ["-t", "%.4f" % dur]
    cmd += ["-blocksize", str(read_blocksize(path))] + (LEAN_PROBE_IN if os.path.splitext(path)[1].lower() in LEAN_PROBE_EXT else [])
    cmd += ["-i", path, "-vn", "-sn", "-dn"]
    if tracks and tracks > 1:
        cmd += ["-filter_complex", "".join("[0:a:%d]" % i for i in range(tracks)) + "amix=inputs=%d:normalize=0:dropout_transition=0[m]" % tracks, "-map", "[m]"]
    else:
        cmd += ["-map", "0:a:0?"]
    return cmd + ["-ac", "1" if mono else "2", "-ar", str(int(rate)), "-f", "f32le", "-"]


def stream_ffmpeg(path, rate, tracks=0, chunk=1 << 20, timeout=1800):
    """Generator of float32 mono blocks (about `chunk` samples) of a whole file's audio, decoded in ONE pass (so a long take costs one decode and no memory beyond a block, and a
    block boundary can never move the samples). Yields nothing when ffmpeg is missing or the file has no audio."""
    ff = meta.tool("ffmpeg")
    if not ff or not HAVE_NP:
        return
    import time
    with drive_slot(path):                                       # one pass at a time from one physical drive (held until the pass ends or the generator is closed)
        p = subprocess.Popen(power.bg(_ff_cmd(ff, path, rate, True, None, None, tracks)), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        t0, rest = time.time(), b""
        try:
            while True:
                b = p.stdout.read(chunk * 4)
                if not b:
                    break
                b = rest + b
                n = len(b) // 4 * 4
                rest = b[n:]
                if n:
                    yield np.frombuffer(b[:n], "<f4").astype(np.float32)
                if time.time() - t0 > timeout:
                    break
        finally:
            try:
                p.stdout.close()
            except OSError:
                pass
            if p.poll() is None:
                p.kill()
            p.wait()


def decode_ffmpeg(path, rate, mono=True, start=None, dur=None, timeout=300, tracks=0):
    """float32 mono samples at `rate` through ffmpeg (any container, any codec). Used for the camera's scratch audio. None when nothing could be decoded."""
    ff = meta.tool("ffmpeg")
    if not ff or not HAVE_NP:
        return None
    rate = min(int(rate), MAX_RATE)
    if rate < 1:
        return None
    cap_s = MAX_DECODE_BYTES / (4.0 * rate * (1 if mono else 2))          # the output is held whole in memory: never more than the budget, whatever the file says
    dur = min(dur, cap_s) if dur else cap_s
    cmd = _ff_cmd(ff, path, rate, mono, start, dur, tracks)
    try:
        with drive_slot(path):
            r = subprocess.run(power.bg(cmd), capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0 or len(r.stdout) < 4:
        return None
    return np.frombuffer(r.stdout[:len(r.stdout) // 4 * 4], "<f4").astype(np.float32)


def lufs_of_channel(path, ch, nch, timeout=240):
    """Integrated loudness of ONE channel (ffmpeg ebur128, BS.1770 / EBU R128). None when ffmpeg cannot say."""
    ff = meta.tool("ffmpeg")
    if not ff:
        return None
    pan = "pan=mono|c0=c%d" % ch if nch > 1 else "anull"
    try:
        r = subprocess.run(power.bg([ff, "-nostdin", "-v", "info", "-i", path, "-af", pan + ",ebur128", "-f", "null", "-"]), capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    m = re.findall(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", r.stderr.decode("utf-8", "replace"))
    if not m:
        return None
    try:
        v = float(m[-1])
    except ValueError:
        return None
    return round(v, 1) if v > -100 else -120.0


def analyze(path, info, lufs=True):
    """Per-track numbers for a decoded WAV: [{ch, name, peak_db, rms_db, lufs, clipped, dead}]. A pass over the file in 1M-frame blocks (never the whole file in memory)."""
    if not HAVE_NP or not info or not info.get("ok"):
        return None
    ch = info["format"]["channels"]
    peak = np.zeros(ch)
    sq = np.zeros(ch)
    clip = np.zeros(ch, np.int64)
    thr = 10 ** (CLIP_DB / 20)
    n = 0
    pos = 0
    while pos < info["frames"]:
        b = read_block(path, info, pos, BLOCK)
        if b is None:
            return None
        if not len(b):
            break
        a = np.abs(b)
        peak = np.maximum(peak, a.max(axis=0))
        sq += (b.astype(np.float64) ** 2).sum(axis=0)
        clip += (a >= thr).sum(axis=0)
        n += len(b)
        pos += len(b)
    names = {t["ch"]: t["name"] for t in ((info.get("ixml") or {}).get("tracks") or [])}
    out = []
    for c in range(ch):
        rms = math.sqrt(sq[c] / n) if n else 0.0
        t = {"ch": c + 1, "name": names.get(c + 1) or "Tr%d" % (c + 1), "peak_db": db_of(peak[c]), "rms_db": db_of(rms), "lufs": None, "clipped": int(clip[c]), "dead": db_of(peak[c]) <= DEAD_DB}
        out.append(t)
    if lufs:
        for c in range(ch):
            out[c]["lufs"] = -120.0 if out[c]["dead"] else lufs_of_channel(path, c, ch)
    return out


def chips(info, tracks, project_rate=48000, tc_issues=()):
    """The sound QC chips: [{id, level (ok|warn|bad), text}]. Same idea as the video verify chips: say what is wrong in a few words, nothing when all is well."""
    out = []
    if not info or not info.get("ok"):
        return [{"id": "corrupt", "level": "bad", "text": "Unreadable: %s" % ((info or {}).get("error") or "unknown")}]
    for p in info.get("problems") or []:
        if p.startswith("compressed"):
            continue
        if p.startswith("the audio ends in the middle of a sample frame"):
            out.append({"id": "stray_bytes", "level": "warn", "text": p})                  # harmless: never a failed decode (card safety B.4)
        elif p.startswith("the recording was never finalized") or p.startswith("the data chunk says 0 bytes"):
            out.append({"id": "unfinalized", "level": "bad", "text": p})
        else:
            out.append({"id": "truncated", "level": "bad", "text": p})
    if tracks:
        cl = [t for t in tracks if t["peak_db"] >= CLIP_DB and not t["dead"]]
        if cl and (info.get("format") or {}).get("float"):
            # 32-bit float cannot clip: a peak above 0 dBFS is only a loud file that needs its gain turned down in the mix
            out.append({"id": "over0", "level": "warn", "text": "Over 0 dBFS on %s (peak %s dBFS, 32-bit float: not clipped)" % (", ".join(t["name"] for t in cl[:4]), max(t["peak_db"] for t in cl))})
        elif cl:
            hard = [t for t in cl if t.get("clipped", CLIP_MIN_SAMPLES) >= CLIP_MIN_SAMPLES]
            soft = [t for t in cl if t not in hard]
            if hard:
                out.append({"id": "clipping", "level": "bad", "text": "Clipping on %s (%d samples at full scale, peak %s dBFS)" % (
                    ", ".join(t["name"] for t in hard[:4]), sum(t.get("clipped", 0) for t in hard), max(t["peak_db"] for t in hard))})
            if soft:
                out.append({"id": "touches0", "level": "warn", "text": "Touches full scale on %s (%d sample%s, peak %s dBFS)" % (
                    ", ".join(t["name"] for t in soft[:4]), sum(t.get("clipped", 0) for t in soft), "" if sum(t.get("clipped", 0) for t in soft) == 1 else "s", max(t["peak_db"] for t in soft))})
        dd = [t for t in tracks if t["dead"]]
        if dd:
            out.append({"id": "dead", "level": "warn", "text": "Silent or dead: %s" % ", ".join(t["name"] for t in dd[:6])})
    rate = (info.get("format") or {}).get("rate")
    if rate and project_rate and rate != int(project_rate):
        out.append({"id": "rate", "level": "warn", "text": "Sample rate %d Hz, the project is %d Hz" % (rate, int(project_rate))})
    if info.get("tc_mismatch"):
        out.append({"id": "tc", "level": "warn", "text": "Timecode in bext and iXML disagree (%d vs %d samples)" % (info["tc_mismatch"]["bext"], info["tc_mismatch"]["ixml"])})
    if info.get("tc_source") is None:
        out.append({"id": "tc", "level": "warn", "text": "No start timecode in the file"})
    for t in tc_issues:
        out.append({"id": "tc", "level": "warn", "text": t})
    return out


def waveform_png(path, info, dst, width=440, height=96):
    """A min/max waveform picture of the mix (all live tracks averaged) as a PNG. Returns dst, or None when it cannot be drawn."""
    if not HAVE_NP or not info or not info.get("ok") or not info.get("frames"):
        return None
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    frames = info["frames"]
    edges = np.linspace(0, frames, width + 1).astype(np.int64)
    lo = np.zeros(width)
    hi = np.zeros(width)
    step = max(1, frames // (width * 64))                     # sparse sampling: a picture does not need every sample
    pos = 0
    CH = 1 << 18
    cols = np.zeros(width, np.int64)
    while pos < frames:
        b = read_block(path, info, pos, CH)
        if b is None or not len(b):
            break
        m = b.mean(axis=1) if b.shape[1] > 1 else b[:, 0]
        idx = np.searchsorted(edges, np.arange(pos, pos + len(m)), side="right") - 1
        idx = np.clip(idx, 0, width - 1)
        for c in np.unique(idx):
            seg = m[idx == c]
            lo[c] = min(lo[c], float(seg.min()))
            hi[c] = max(hi[c], float(seg.max()))
        pos += len(m)
    mx = max(float(np.abs(lo).max()), float(hi.max()), 1e-4)
    img = Image.new("RGB", (width, height), (24, 28, 36))
    d = ImageDraw.Draw(img)
    mid = height // 2
    d.line([(0, mid), (width, mid)], fill=(60, 66, 80))
    for x in range(width):
        a = mid - int(hi[x] / mx * (mid - 2))
        b = mid - int(lo[x] / mx * (mid - 2))
        d.line([(x, a), (x, max(b, a))], fill=(96, 190, 150))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    img.save(dst, "PNG")
    return dst


def waveform_jpg_as_thumb(path, info, dst_dir, key):
    """The clip thumbnail for a sound file: a waveform PNG saved under the thumbs folder; returns the thumbs record list video clips use ([{kind, frame, path, sha256, w}])."""
    dst = os.path.join(dst_dir, hashlib.sha1(key.encode()).hexdigest()[:16] + "-wave.png")
    if waveform_png(path, info, dst) is None:
        return []
    return [{"kind": "poster", "frame": 0, "path": dst, "sha256": hashlib.sha256(open(dst, "rb").read()).hexdigest(), "w": 440}]


def preview(path, info, track, dst):
    """Transcode for the browser: track 'mix' (all tracks to stereo) or a channel number (one track, mono) -> an MP3 at `dst`. Cached by the caller. -> dst or None."""
    ff = meta.tool("ffmpeg")
    if not ff or not info or not info.get("ok"):
        return None
    nch = info["format"]["channels"]
    if track in (None, "mix"):
        af = "pan=stereo|c0=%s|c1=%s" % ("+".join("c%d" % i for i in range(nch)) if nch < 3 else "c0+c2+c4+c6"[:0] or "+".join("c%d" % i for i in range(0, nch, 2)),
                                         "+".join("c%d" % i for i in range(nch)) if nch < 3 else "+".join("c%d" % i for i in range(1, nch, 2)) or "c0")
        if nch == 1:
            af = "anull"
        elif nch == 2:
            af = "anull"
        else:
            af = "pan=stereo|c0=%s|c1=%s" % ("+".join("%.3f*c%d" % (1.0 / math.ceil(nch / 2), i) for i in range(0, nch, 2)), "+".join("%.3f*c%d" % (1.0 / max(1, nch // 2), i) for i in range(1, nch, 2)))
    else:
        c = int(track) - 1
        if not 0 <= c < nch:
            return None
        af = "pan=mono|c0=c%d" % c
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".partial"
    try:
        r = subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-i", path, "-vn", "-af", af, "-ar", "44100", "-b:a", "160k", "-f", "mp3", tmp], capture_output=True, timeout=600)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0 or not os.path.isfile(tmp):
        return None
    os.rename(tmp, dst)
    return dst
