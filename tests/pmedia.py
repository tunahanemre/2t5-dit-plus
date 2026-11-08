"""Synthetic media for the player / dailies tests: every frame carries its own number as 8 black / white blocks (a bit pattern), so a decoded picture says which frame it is.
Sources are written with the bundled ffmpeg into the sandbox (never a project drive, never STUDIO-SYS-02)."""
import io, os, subprocess
from dit import meta

W, H = 640, 360


def ff():
    return meta.tool("ffmpeg")


def rate(fps):
    return {23.976: "24000/1001", 29.97: "30000/1001", 59.94: "60000/1001"}.get(fps, str(fps))


def make_numbered(path, fps=25, dur=3.0, tc="10:00:00:00", offset=0, vcodec="h264", audio="aac", size=(W, H), reel=None, a_ch=2, fmt=None):
    """A clip whose frame k shows the number k + offset. vcodec: h264 (native in a browser) | prores (needs a proxy) | hevc. audio: aac | pcm | None."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    w, h = size
    expr = "if(eq(mod(floor((N+%d)/pow(2,floor(X/%d))),2),1),235,16)" % (offset, w // 8)
    cmd = [ff(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=%dx%d:r=%s:d=%.4f,format=yuv420p,geq=lum='%s':cb=128:cr=128" % (w, h, rate(fps), dur, expr)]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=f=440:r=48000:d=%.4f" % dur]
    cmd += {"h264": ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "6", "-pix_fmt", "yuv420p", "-g", "12"], "hevc": ["-c:v", "libx265", "-preset", "ultrafast", "-crf", "8", "-pix_fmt", "yuv420p",
            "-x265-params", "log-level=error"], "prores": ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"]}[vcodec]
    if audio:
        cmd += (["-c:a", "aac", "-b:a", "128k"] if audio == "aac" else ["-c:a", "pcm_s16le"]) + ["-ac", str(a_ch)]
    if tc:
        cmd += ["-timecode", tc]
    if reel:
        cmd += ["-metadata:s:v:0", "reel_name=" + reel]
    cmd += ["-f", fmt or ("mp4" if path.lower().endswith((".mp4", ".m4v")) else "mov"), path]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def number_of(jpeg_bytes, width=None):
    """The frame number a decoded picture shows (8 bits), or None."""
    from PIL import Image
    im = Image.open(io.BytesIO(jpeg_bytes) if isinstance(jpeg_bytes, (bytes, bytearray)) else jpeg_bytes).convert("L")
    w, h = im.size
    n = 0
    for b in range(8):
        n |= (1 if im.getpixel((int((b + 0.5) * w / 8), h // 4)) > 128 else 0) << b
    return n


def probe(path, entries="stream=codec_type,codec_name,r_frame_rate,nb_read_packets,channels,width,height:stream_tags=timecode,reel_name"):
    import json
    r = subprocess.run([meta.tool("ffprobe"), "-v", "error", "-count_packets", "-show_entries", entries, "-of", "json", path], capture_output=True, check=True)
    return json.loads(r.stdout)["streams"]


def still(path, frame, fps, out_png, vf=""):
    """Frame `frame` of a file as a PNG (exact: select by index)."""
    vfs = "select=eq(n\\,%d)" % frame + ("," + vf if vf else "")
    subprocess.run([ff(), "-v", "error", "-y", "-i", path, "-vf", vfs, "-frames:v", "1", out_png], check=True, capture_output=True)
    return out_png


def make_bars(path, fps=25, dur=1.0, tc="10:00:00:00", size=(W, H)):
    """Colourful mid-tone picture (testsrc2) for the LUT tests: the numbered clips are pure black / white, which a LUT hardly changes."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cmd = [ff(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=%dx%d:r=%s:d=%.3f" % (size[0], size[1], rate(fps), dur), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "6", "-pix_fmt", "yuv420p",
           "-timecode", tc, "-f", "mp4" if path.endswith(".mp4") else "mov", path]
    subprocess.run(cmd, check=True, capture_output=True)
    return path
