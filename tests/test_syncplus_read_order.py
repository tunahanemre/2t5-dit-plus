"""SYNC+ audio reads from ONE physical drive run one at a time (a spinning USB drive asked for several files at once seeks back and forth and read 3.6 MB/s); different drives run in
parallel; a solid-state drive gets a few readers; the decoded samples do not depend on the read size. Synthetic media only."""
import os, subprocess, threading, time
import numpy as np
import pytest
import avsynth as S
from sp_rig import mic, R  # noqa: F401
from dit import avsync, camalign, soundqc


def _run_threads(n, key_of, hold=0.15):
    """n threads each hold a drive slot for `hold` s; -> the most that were inside at once, per drive key and overall."""
    cur, peak, tot, lock = {}, {}, [0, 0], threading.Lock()

    def work(i):
        with soundqc.drive_slot(key_of(i)):
            k = soundqc.drive_of(key_of(i))["key"]
            with lock:
                cur[k] = cur.get(k, 0) + 1; tot[0] += 1
                peak[k] = max(peak.get(k, 0), cur[k]); tot[1] = max(tot[1], tot[0])
            time.sleep(hold)
            with lock:
                cur[k] -= 1; tot[0] -= 1
    ts = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return peak, tot[1]


@pytest.fixture
def fake_drives(monkeypatch):
    soundqc._SLOTS.clear()
    table = {"/spin1": {"key": "disk8", "ssd": None}, "/spin1b": {"key": "disk8", "ssd": None}, "/spin2": {"key": "disk9", "ssd": False}, "/fast": {"key": "disk1", "ssd": True}}

    def drive_of(path):
        for p, v in table.items():
            if str(path).startswith(p + "/"):
                return v
        return {"key": "?", "ssd": None}
    monkeypatch.setattr(soundqc, "drive_of", drive_of)
    yield table
    soundqc._SLOTS.clear()


def test_one_reader_at_a_time_on_one_drive_even_across_volumes_of_that_disk(fake_drives):
    peak, tot = _run_threads(6, lambda i: ("/spin1/a%d.mov" if i % 2 else "/spin1b/b%d.mov") % i)
    assert peak == {"disk8": 1} and tot == 1


def test_two_drives_read_in_parallel(fake_drives):
    peak, tot = _run_threads(6, lambda i: ("/spin1/a%d.mov" if i % 2 else "/spin2/b%d.mov") % i)
    assert peak == {"disk8": 1, "disk9": 1} and tot == 2


def test_a_solid_state_drive_gets_several_readers(fake_drives):
    peak, tot = _run_threads(6, lambda i: "/fast/a%d.mov" % i)
    assert 2 <= peak["disk1"] <= soundqc.SSD_PARALLEL


def test_real_reads_of_clips_on_two_drives(tmp_path, monkeypatch, fake_drives):
    ffs = {}
    for d in ("spin1", "spin2"):
        for i in range(2):
            ffs[(d, i)] = S.make_video(str(tmp_path / d / ("A00%dC001.mov" % i)), mic(S.speech(6, R, 5 + i), 1), R, 25, "", "2026-01-01T10:00:00Z")
    table = dict(fake_drives)
    table[str(tmp_path / "spin1")] = {"key": "disk8", "ssd": None}
    table[str(tmp_path / "spin2")] = {"key": "disk9", "ssd": None}

    def drive_of(path):
        for p, v in table.items():
            if str(path).startswith(p + "/"):
                return v
        return {"key": "?", "ssd": None}
    monkeypatch.setattr(soundqc, "drive_of", drive_of)
    orig = subprocess.Popen
    live, peak, lock = {}, {}, threading.Lock()

    class Spy(orig):
        def __init__(self, args, *a, **k):
            super().__init__(args, *a, **k)
            self._k = drive_of([x for x in args if isinstance(x, str) and x.startswith(str(tmp_path))][0])["key"] if any(isinstance(x, str) and x.startswith(str(tmp_path)) for x in args) else None
            self._open = self._k is not None
            if self._open:
                with lock:
                    live[self._k] = live.get(self._k, 0) + 1
                    peak[self._k] = max(peak.get(self._k, 0), live[self._k])

        def wait(self, *a, **k):
            r = super().wait(*a, **k)
            if self._open:
                self._open = False
                with lock:
                    live[self._k] -= 1
            return r
    monkeypatch.setattr(subprocess, "Popen", Spy)
    vids = [{"rel": os.path.basename(p), "key": (1, p), "m": {"technical": {"duration": 6.0, "audio": "pcm"}}} for p in ffs.values()]
    camalign.forget()
    camalign.prefetch([(v, v["key"][1]) for v in vids], workers=4)
    assert peak and all(v == 1 for v in peak.values()), peak                    # never two ffmpeg at once on one drive
    assert set(peak) == {"disk8", "disk9"}
    assert all(camalign.audio_of(v, v["key"][1]) is not None for v in vids)


@pytest.mark.parametrize("fmt,codec,ext", [("mov", "pcm_s16le", ".mov"), ("mp4", "aac", ".insv")])
def test_the_decoded_samples_do_not_depend_on_the_read_size(tmp_path, monkeypatch, fmt, codec, ext):
    p = S.make_video(str(tmp_path / ("VID_20250309_211032_00_002" + ext)), mic(S.speech(8, R, 3), 1), R, 25, "", "2026-01-01T10:00:00Z", audio_codec=codec, fmt=fmt)
    got = {}
    for bs in ("4096", "65536", "262144", "1048576"):
        monkeypatch.setenv("DIT_AUDIO_BLOCKSIZE", bs)
        cmd = soundqc._ff_cmd("ffmpeg", p, 48000, True, None, None, 0)
        assert cmd[cmd.index("-blocksize") + 1] == bs
        got[bs] = soundqc.decode_ffmpeg(p, 48000, True)
    ref = got["4096"]
    assert ref is not None and len(ref) > 48000
    assert all(np.array_equal(ref, v) for v in got.values())
    monkeypatch.delenv("DIT_AUDIO_BLOCKSIZE")
    assert soundqc.read_blocksize(p) in (4096, *soundqc.SPIN_BLOCK.values())     # solid state: 4 KB; spinning: what the measurement chose
