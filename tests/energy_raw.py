"""Measurement, not a test: CPU time and the app's energy model for one player-proxy build of a RED, an ARRIRAW and a Blackmagic RAW clip through the REAL engine (background QoS, the
same queue and ffmpeg line the app runs). Run by path (pytest collects an explicitly named file):
    ~/.2t5-dit/test-venv/bin/python -m pytest tests/energy_raw.py -s -q
CPU seconds are the children's user+sys (REDline under Rosetta, art-cmd, ffmpeg, braw2raw). GPU time is NOT in them (art-cmd renders on Metal, REDline on OpenCL / the GPU): the
joules below are the app's CPU model (2.6 W per busy core + 1 W base), a ranking, not a power meter (`powermetrics` needs root)."""
import os, resource, subprocess, time
import pytest
from helpers_lite import lite
from pfix import pj, drain
from dit import decoders, proxy

SAMPLES = os.environ.get("DIT_TEST_RAW_SAMPLES") or __import__("tempfile").gettempdir() + "/dit-sandbox/_tmp/dit-raw-samples"
CLIPS = {"arri": (SAMPLES + "/DW0001C021_251020_132307_a1I7H.mxf", "DW0001C021.mxf", 165, 24.0, "ARRIRAW 2048x1152 (ALEXA 35 Xtreme) -> 1080p"),
         "r3d": (SAMPLES + "/red/A007_A039_1108RZ_001.R3D", "A007_A039_1108RZ_001.R3D", 337, 23.976, "R3D 4096x2160 (KOMODO 6K LQ) -> 1080p"),
         "braw": ("/Applications/Blackmagic RAW/Blackmagic RAW SDK/Media/sample.braw", "A001_C001.braw", 1, 24.0, "BRAW 4608x2592 (SDK sample, ONE frame) -> 1080p")}
W_CORE, W_BASE = 2.6, 1.0
ROWS = []


def cpu():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime


def row(name, what, wall, c, frames, fps):
    j = c * W_CORE + wall * W_BASE
    wh_hour = j / frames * fps * 3600 / 3600.0
    print("MEASURE %-5s %-34s wall %6.2fs  cpu %7.2fs  frames %3d  cpu %6.1f ms/frame  model %5.1f J  = %5.1f Wh per hour of footage" % (name, what, wall, c, frames, c / frames * 1000, j, wh_hour))


@pytest.mark.parametrize("fam", ["arri", "r3d", "braw"])
def test_measure(pj, fam):
    path, rel, frames, fps, label = CLIPS[fam]
    if not os.path.isfile(path) or not decoders.can_decode(fam):
        pytest.skip("no decoder / sample for " + fam)
    jid = pj.add_links("CARDM" + fam, {rel: path})
    # (a) the decoder alone: the vendor tool writing the 1080p ProRes intermediate (BRAW: one frame through braw2raw)
    d = os.path.join(pj.root, "dec")
    os.makedirs(d)
    c0, t0 = cpu(), time.time()
    if fam == "braw":
        info = decoders.braw_info(path)
        scale, w, h = decoders.braw_scale(info, 1920)
        subprocess.run(["/usr/sbin/taskpolicy", "-b"] + decoders.braw_pipe_cmd(path, 0, 1, scale), capture_output=True, check=True)
    else:
        argv, out, env, err = decoders.intermediate_cmd(fam, path, 1920, d, "lt")
        subprocess.run(["/usr/sbin/taskpolicy", "-b"] + argv, capture_output=True, cwd=d, check=True)
    row(fam, "decoder only", time.time() - t0, cpu() - c0, frames, fps)
    # (b) the whole player-proxy build through the app's own queue
    wk = pj.worker()
    proxy.request(jid, rel, now=True)
    c0, t0 = cpu(), time.time()
    assert drain(wk) == 1
    row(fam, "whole player proxy (decode+x264)", time.time() - t0, cpu() - c0, frames, fps)
    print("MEASURE", fam, label)
