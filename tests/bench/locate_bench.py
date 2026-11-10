#!/usr/bin/env python3
"""DEV-ONLY bench for the object finder (spec Wave 0a/0b): starts a LocateAnything worker through the shared model lock, runs prompts on sandbox frames and writes a result JSON
with per-prompt timings and the worker's memory footprint.  It lives in tests/bench/ on purpose: no shipped folder may hold a studio path, and the bench needs the worker's location,
which it reads from the environment (or flags), never from a default:

  DIT_LOCATE_PY      the venv python that has torch + transformers
  DIT_LOCATE_WORKER  the worker script (the Shots shotlib/locate_worker.py until dit/locate_worker.py exists)
  DIT_LOCATE_MODEL   the model folder
  DIT_LOCATE_HF_HOME optional HF cache folder

  bench measure --frames a.jpg b.jpg --prompts 1,3,7 --runs 2 --out r.json           T1 (seconds per prompt for 1/3/7 prompts per frame)
  bench measure ... --empty-cache --watermark 0.7 --max-new-tokens 256                T2 knobs (footprint with and without)
  bench repeat  --frames a.jpg --times 5 --out r.json                                 T3 (same frame N times with sample:false: how often is the answer identical)

Everything runs through dit/locate_lock.py: want file, flock wait, release (rewritten, never deleted).  Nothing here touches media, a card or the live servers."""
from __future__ import annotations
import argparse
import json
import os
import re
import select
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from dit import locate_lock                                    # noqa: E402

# the seven prompts of spec 4.3 (groups A-G); label lists are fixed by T5
GROUPS = {
    "A": ["person", "face", "hand", "dog", "cat", "horse", "bird"],
    "B": ["clapperboard", "clap board", "color chart"],
    "C": ["car", "motorcycle", "bicycle", "truck", "bus", "steering wheel", "road", "street"],
    "D": ["phone", "laptop", "screen", "gun", "knife", "cigarette"],
    "E": ["glass", "bottle", "cup", "food", "book", "bag"],
    "F": ["table", "chair", "bed", "door", "window", "mirror", "stairs", "building"],
    "G": ["tree", "sky", "water", "sea", "mountain", "fire", "smoke"],
    "H": ["boom microphone", "light stand", "camera", "tripod"],               # unproven, in no preset
}
PROMPTS = {g: "</c>".join(v) for g, v in GROUPS.items()}


def footprint_mb(pid: int) -> float | None:
    try:
        out = subprocess.run(["/usr/bin/footprint", "-p", str(pid)], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"Footprint:\s*([\d.]+)\s*(KB|MB|GB)", out)
    if not m:
        return None
    return float(m.group(1)) * {"KB": 1 / 1024, "MB": 1.0, "GB": 1024.0}[m.group(2)]


class BenchWorker:
    def __init__(self, a):
        py = a.py or os.environ.get("DIT_LOCATE_PY")
        script = a.worker or os.environ.get("DIT_LOCATE_WORKER")
        model = a.model or os.environ.get("DIT_LOCATE_MODEL")
        if not (py and script and model):
            sys.exit("set DIT_LOCATE_PY, DIT_LOCATE_WORKER and DIT_LOCATE_MODEL (or the flags): the bench has no studio default")
        env = dict(os.environ, HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false", PYTHONUNBUFFERED="1")
        if os.environ.get("DIT_LOCATE_HF_HOME"):
            env["HF_HOME"] = os.environ["DIT_LOCATE_HF_HOME"]
        if a.empty_cache:
            env["LOCATE_EMPTY_CACHE"] = "1"
        if a.watermark:
            env["LOCATE_MPS_WATERMARK"] = str(a.watermark)
        cmd = [py, "-I", script, "--model", model, "--device", "mps", "--max-new-tokens", str(a.max_new_tokens)]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        self.buf = b""
        r = self.read(600)
        if r.get("error") == "model busy" or self.p.poll() == 3:
            raise locate_lock.ModelBusy("model busy")
        if not r.get("ready"):
            raise RuntimeError("worker did not start: %r" % (r,))
        self.ready = r

    def read(self, timeout):
        end = time.time() + timeout
        fd = self.p.stdout.fileno()
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                if line.startswith(b"@@"):
                    return json.loads(line[2:].decode("utf-8", "replace"))
            if time.time() > end:
                raise TimeoutError("worker silent")
            if select.select([fd], [], [], 1.0)[0]:
                chunk = os.read(fd, 65536)
                if not chunk:
                    return {"error": "closed", "rc": self.p.poll()}
                self.buf += chunk

    def locate(self, rid, image, prompt, sample=False, max_side=1280, timeout=240):
        self.p.stdin.write((json.dumps({"id": rid, "image": image, "prompt": prompt, "max_side": max_side, "sample": sample}) + "\n").encode())
        self.p.stdin.flush()
        t0 = time.time()
        r = self.read(timeout)
        r["wall"] = round(time.time() - t0, 3)
        return r

    def close(self):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.p.terminate()                                  # own child only
            try:
                self.p.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.p.kill()


def with_model(a, fn):
    """want -> wait -> worker -> fn(worker, client) -> close worker -> release (the want file is rewritten, never deleted)."""
    c = locate_lock.Client()
    waits = []
    ok = c.acquire(timeout=a.wait_s, poll=3, on_wait=lambda s: waits.append(s))
    if not ok:
        c.release()
        return {"error": "another program kept the model for %ds" % a.wait_s}
    w = None
    try:
        for attempt in range(5):
            try:
                w = BenchWorker(a)
                break
            except locate_lock.ModelBusy:
                time.sleep(5)
        if w is None:
            return {"error": "model busy after 5 tries"}
        out = fn(w, c)
        out["waited_for_model_s"] = round(waits[-1], 1) if waits else 0.0
        return out
    finally:
        if w:
            w.close()
        c.release()


def frames_of(a):
    out = []
    for f in a.frames:
        if os.path.isdir(f):
            out += sorted(os.path.join(f, n) for n in os.listdir(f) if n.lower().endswith((".jpg", ".jpeg", ".png")))
        else:
            out.append(f)
    if not out:
        sys.exit("no frames")
    return out


def measure(a):
    frames = frames_of(a)

    def go(w, c):
        res = {"ready": w.ready, "footprint_after_load_mb": footprint_mb(w.p.pid), "knobs": {"empty_cache": a.empty_cache, "watermark": a.watermark, "max_new_tokens": a.max_new_tokens},
               "by_prompts": {}, "peak_footprint_mb": 0.0}
        keys = [g for g in PROMPTS if g != "H"]
        for n in [int(x) for x in a.prompts.split(",")]:
            rows = []
            for run in range(a.runs):
                for fr in frames:
                    t0 = time.time()
                    per = []
                    for g in keys[:n]:
                        r = w.locate("%s|%s|%d" % (os.path.basename(fr), g, run), fr, PROMPTS[g])
                        per.append({"grp": g, "ok": r.get("ok"), "seconds": r.get("seconds"), "wall": r.get("wall"), "boxes": len(r.get("detections") or []), "error": r.get("error")})
                        fp = footprint_mb(w.p.pid)
                        if fp:
                            res["peak_footprint_mb"] = max(res["peak_footprint_mb"], fp)
                    rows.append({"frame": fr, "run": run, "frame_wall": round(time.time() - t0, 3), "prompts": per})
            secs = [p["seconds"] for r in rows for p in r["prompts"] if p.get("seconds")]
            secs.sort()
            res["by_prompts"][str(n)] = {"units": len(secs), "median_s": secs[len(secs) // 2] if secs else None, "mean_s": round(sum(secs) / len(secs), 3) if secs else None,
                                         "max_s": secs[-1] if secs else None, "frame_wall_median_s": sorted(r["frame_wall"] for r in rows)[len(rows) // 2], "rows": rows}
        res["footprint_end_mb"] = footprint_mb(w.p.pid)
        return res
    return with_model(a, go)


def repeat(a):
    fr = frames_of(a)[0]

    def go(w, c):
        answers = []
        for i in range(a.times):
            answers.append(w.locate("rep%d" % i, fr, PROMPTS["A"], sample=False).get("answer"))
        same = sum(1 for x in answers if x == answers[0])
        return {"frame": fr, "times": a.times, "identical_to_first": same, "identical_rate": round(same / len(answers), 3), "answers": answers}
    return with_model(a, go)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["measure", "repeat"])
    ap.add_argument("--frames", nargs="+", required=True)
    ap.add_argument("--prompts", default="1,3,7")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--times", type=int, default=5)
    ap.add_argument("--empty-cache", action="store_true")
    ap.add_argument("--watermark", type=float, default=0.0)
    ap.add_argument("--max-new-tokens", type=int, default=768)
    ap.add_argument("--wait-s", type=int, default=600)
    ap.add_argument("--py"), ap.add_argument("--worker"), ap.add_argument("--model")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    res = measure(a) if a.cmd == "measure" else repeat(a)
    txt = json.dumps(res, indent=1)
    if a.out:
        with open(a.out, "w") as f:
            f.write(txt)
    print(txt if not a.out else "wrote %s" % a.out)
    return 0 if "error" not in res else 2


if __name__ == "__main__":
    sys.exit(main())
