"""Synthetic dual-system media for the sound/video sync tests: speech-like audio, BWF/poly WAV writer (bext + iXML), a video with scratch audio and timecode, and a
helper that turns a folder of files into a job with clip rows (real clipmeta.build, so the real probe / bwf / QC code runs)."""
import hashlib, json, os, struct, subprocess
import numpy as np
from dit import db, meta, clipmeta

SANDBOX_AV = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/av-sync"


def speech(sec, rate=48000, seed=1):
    """Noise carrier (200 Hz - 4 kHz) shaped by a random syllable-like envelope: has the sharp, non-repeating structure a correlation needs."""
    rng = np.random.default_rng(seed)
    n = int(sec * rate)
    c = rng.standard_normal(n)
    F = np.fft.rfft(c)
    fr = np.fft.rfftfreq(n, 1 / rate)
    F[(fr < 200) | (fr > 4000)] = 0
    c = np.fft.irfft(F, n)
    k = int(rate / 100)
    e = rng.standard_normal(n // k + 2)
    e = np.convolve(e, np.ones(5) / 5, mode="same")
    env = np.interp(np.arange(n), np.arange(len(e)) * k, np.abs(e)) ** 1.5
    x = c * env
    return (x / np.abs(x).max() * 0.5).astype(np.float32)


def _chunk(cid, body):
    return cid + struct.pack("<I", len(body)) + body + (b"\0" if len(body) & 1 else b"")


def write_wav(path, data, rate=48000, bits=24, tc_samples=None, originator="", originator_ref="", date="2026-11-07", time="10:00:00", ixml=None, tracks=None, truncate_to=None,
              unfinalized=False, description=""):
    """data: float array [n, ch] (or [n]). Writes a PCM WAV with an optional bext and iXML chunk. Returns the path."""
    d = np.asarray(data, np.float32)
    if d.ndim == 1:
        d = d[:, None]
    n, ch = d.shape
    if bits == 16:
        pcm = (np.clip(d, -1, 1) * 32767).astype("<i2").tobytes()
    elif bits == 24:
        v = (np.clip(d, -1, 1) * 8388607).astype("<i4").reshape(-1)
        pcm = np.frombuffer(v.tobytes(), np.uint8).reshape(-1, 4)[:, :3].tobytes()
    else:
        pcm = (np.clip(d, -1, 1) * 2147483647).astype("<i4").tobytes()
    ba = ch * bits // 8
    fmt = struct.pack("<HHIIHH", 1, ch, rate, rate * ba, ba, bits)
    body = _chunk(b"fmt ", fmt)
    if tc_samples is not None or originator or description:
        b = description.encode()[:256].ljust(256, b"\0") + originator.encode()[:32].ljust(32, b"\0") + originator_ref.encode()[:32].ljust(32, b"\0") + date.encode()[:10].ljust(10, b"\0") \
            + time.encode()[:8].ljust(8, b"\0") + struct.pack("<II", (tc_samples or 0) & 0xFFFFFFFF, (tc_samples or 0) >> 32) + struct.pack("<H", 1) + b"\0" * 64 + b"\0" * 190
        body += _chunk(b"bext", b)
    if ixml is not None or tracks:
        ix = ixml or {}
        x = ["<?xml version=\"1.0\" encoding=\"UTF-8\"?><BWFXML><IXML_VERSION>1.5</IXML_VERSION>"]
        for k in ("PROJECT", "SCENE", "TAKE", "TAPE", "NOTE", "CIRCLED", "WILD_TRACK", "FALSE_START", "NO_GOOD"):
            if k in ix:
                x.append("<%s>%s</%s>" % (k, ix[k], k))
        if "TIMECODE_RATE" in ix or tc_samples is not None:
            x.append("<SPEED>%s<TIMECODE_FLAG>%s</TIMECODE_FLAG><FILE_SAMPLE_RATE>%d</FILE_SAMPLE_RATE><AUDIO_BIT_DEPTH>%d</AUDIO_BIT_DEPTH>"
                     "<TIMESTAMP_SAMPLE_RATE>%d</TIMESTAMP_SAMPLE_RATE><TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI>%d</TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI><TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO>%d</TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO></SPEED>"
                     % ("" if ix.get("NO_TC_RATE") else "<TIMECODE_RATE>%s</TIMECODE_RATE>" % ix.get("TIMECODE_RATE", "25/1"), ix.get("TIMECODE_FLAG", "NDF"), rate, bits, rate, (tc_samples or 0) >> 32, (tc_samples or 0) & 0xFFFFFFFF))
        if ix.get("FILE_SET"):
            x.append("<FILE_SET>" + "".join("<%s>%s</%s>" % (k, v, k) for k, v in ix["FILE_SET"].items()) + "</FILE_SET>")
        if ix.get("FILE_UID"):
            x.append("<FILE_UID>%s</FILE_UID>" % ix["FILE_UID"])
        if tracks:
            x.append("<TRACK_LIST><TRACK_COUNT>%d</TRACK_COUNT>" % len(tracks) + "".join("<TRACK><CHANNEL_INDEX>%d</CHANNEL_INDEX><INTERLEAVE_INDEX>%d</INTERLEAVE_INDEX><NAME>%s</NAME><FUNCTION>%s</FUNCTION></TRACK>" % (i + 1, i + 1, t, t) for i, t in enumerate(tracks)) + "</TRACK_LIST>")
        if ix.get("USER"):
            x.append("<USER>" + "".join("<%s>%s</%s>" % (k, v, k) for k, v in ix["USER"].items()) + "</USER>")
        x.append("</BWFXML>")
        body += _chunk(b"iXML", "".join(x).encode())
    dsz = len(pcm)
    body += b"data" + struct.pack("<I", 0xFFFFFFFF if unfinalized else dsz) + pcm + (b"\0" if dsz & 1 else b"")
    out = b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body
    if truncate_to:
        out = out[:truncate_to]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(out)
    return path


def tc_samples_of(label, fps, rate=48000):
    from dit import tc
    return int(round(tc.label_to_seconds(label, fps) * rate))


def make_video(path, audio, rate=48000, fps=25, tc="10:00:00:00", creation="2026-11-07T10:00:00Z", dur=None, audio_codec="pcm_s16le", has_audio=True, fmt="mov", tags=None):
    """A small H.264 clip with timecode and a scratch audio track (`audio`: mono float array at `rate`, or None). Returns the path."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    ff = meta.tool("ffmpeg")
    if not ff:
        raise RuntimeError("the bundled ffmpeg is missing or fails its checksum (vendor/ffmpeg is gitignored: a fresh git worktree needs vendor/ffmpeg/ffmpeg and ffprobe copied from the release worktree)")
    if audio is not None and dur is None:
        dur = len(audio) / rate
    tmpw = path + ".src.wav"
    cmd = [ff, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=%s:d=%.3f" % (("24000/1001" if abs(fps - 23.976) < .01 else str(fps)), dur)]
    if audio is not None and has_audio:
        write_wav(tmpw, audio, rate, 16)
        cmd += ["-i", tmpw, "-c:a", audio_codec, "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "12"] + (["-timecode", tc] if tc else []) + ["-metadata", "creation_time=" + creation]
    if tags:                                                      # header tags a camera writes (make, model, serial, camera UUID ...): name -> value, as the container's own metadata keys
        cmd += ["-movflags", "use_metadata_tags"] + [x for k, v in tags.items() for x in ("-metadata", "%s=%s" % (k, v))]
    cmd += ["-f", fmt, path]
    subprocess.run(cmd, check=True, capture_output=True)
    if os.path.exists(tmpw):
        os.remove(tmpw)
    return path


def make_job(root, name, files, project_id=None, day_date="2026-11-07", pname="2026-11-AVSYNC"):
    """Register an already-written folder `root` (files: relative names inside it) as a finished job and run the REAL clipmeta.build on it. Returns the job id."""
    pid = project_id or (db.one("SELECT id FROM project WHERE name=?", (pname,)) or {}).get("id") or db.run("INSERT INTO project(name,client,created) VALUES(?,?,?)", (pname, "T", db.now()))
    d = db.one("SELECT id FROM shoot_day WHERE project_id=? AND date=?", (pid, day_date))
    did = d["id"] if d else db.run("INSERT INTO shoot_day(project_id,n,date) VALUES(?,?,?)", (pid, (db.one("SELECT COUNT(*) n FROM shoot_day WHERE project_id=?", (pid,))["n"] or 0) + 1, day_date))
    jid = db.run("INSERT INTO job(project_id,day_id,state,created,source_name,card_label,roll,algo,total_files,total_bytes,source_verified,source_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (pid, did, "done", db.now(), name, name, name, "xxh64", len(files), 0, 1, "/Volumes/" + name))
    db.run("INSERT INTO job_dest(job_id,role,root,state,rel_dir,verified_files) VALUES(?,?,?,?,?,?)", (jid, "A", root, "complete", "", len(files)))
    for rel in files:
        p = os.path.join(root, rel)
        h = hashlib.md5(open(p, "rb").read(1 << 20) + str(os.path.getsize(p)).encode()).hexdigest()[:16]
        db.run("INSERT INTO job_file(job_id,rel,size,src_hash,state,mtime_ns) VALUES(?,?,?,?,?,?)", (jid, rel, os.path.getsize(p), h, "done", 1))
        db.run("INSERT INTO job_file_dest(job_id,rel,role,state,hash) VALUES(?,?,?,?,?)", (jid, rel, "A", "verified", h))
    clipmeta.build(jid, root)
    return jid


def clip(jid, rel):
    return json.loads(db.one("SELECT meta_json FROM clip WHERE job_id=? AND rel=?", (jid, rel))["meta_json"])
