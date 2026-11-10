"""Object finder model worker (persistent: one process = one model load, about 15 s).  Runs in its OWN environment (Python with torch, transformers, Pillow), started by dit/locate.py as
`<python> -I locate_worker.py --model <folder> --device mps`; it never imports anything from this package.

Protocol:
  stdout  "@@" + JSON per message.  First {"ready":true,"device":..,"load_s":..}; then one reply per request.
          Or {"error":"model busy"} and exit code 3 when another program holds the model lock (a yield, not a failure).
  stdin   one JSON per line: {"id": "...", "image": "/abs.jpg", "prompt": "a</c>b</c>c", "max_side": 1280, "sample": false}
  reply   {"id","ok":true,"size":[w,h],"seconds":s,"answer":str,"detections":[{"label","box_norm1000":[x1,y1,x2,y2]}]}  or {"id","ok":false,"error":str}
Stdin EOF ends the worker (a crashed server closes the pipe, so a worker never outlives it).  SIGTERM is ignored on purpose: the frame in flight finishes; the caller closes stdin to stop.

The model lock: the process that has the model loaded holds an exclusive flock on ~/.2t5-locate-model.lock for its whole life (LOCATE_MODEL_LOCK moves the file; the kernel drops the lock when
the process ends).  It is taken ABOVE the torch import so the busy exit is fast, and inline (stdlib) because under `python -I` this folder is not on sys.path.
Memory knobs, set by the caller through the environment: LOCATE_EMPTY_CACHE=1 empties the MPS cache after every prompt; LOCATE_MPS_WATERMARK sets the MPS high-watermark ratio before torch loads."""
import argparse
import fcntl
import json
import os
import re
import signal
import sys
import time

BOX = re.compile(r"<box><(\d+)><(\d+)><(\d+)><(\d+)></box>")
REF = re.compile(r"<ref>(.*?)</ref>\s*((?:<box>.*?</box>\s*)*)", re.S)
_LOCK_FD = None


def say(obj):
    sys.stdout.write("@@" + json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def take_model_lock(tries=8, wait_s=0.5):
    global _LOCK_FD
    p = os.environ.get("LOCATE_MODEL_LOCK") or os.path.join(os.path.expanduser("~"), ".2t5-locate-model.lock")
    fd = os.open(p, os.O_RDWR | os.O_CREAT, 0o644)
    for _ in range(max(1, tries)):                                           # a short retry covers the check-then-start race with a holder that is just closing
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _LOCK_FD = fd
            try:
                os.ftruncate(fd, 0)
                os.write(fd, ("%d\n" % os.getpid()).encode())
            except OSError:
                pass
            return True
        except OSError:
            time.sleep(wait_s)
    os.close(fd)
    return False


if __name__ == "__main__" and not os.environ.get("LOCATE_WORKER_NO_LOCK") and not take_model_lock():
    say({"error": "model busy"})
    sys.exit(3)

if os.environ.get("LOCATE_MPS_WATERMARK"):
    os.environ["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = os.environ["LOCATE_MPS_WATERMARK"]


def parse(answer):
    """Answer -> [{label, box_norm1000}].  The model answers `<ref>car</ref><box><329><660><512><767></box><ref>bus</ref><box>None</box>`; each <ref> is read with ITS boxes.
    An answer without <ref> tags falls back to the `label<box>..` grouping."""
    if "<ref>" in answer:
        out = []
        for m in REF.finditer(answer):
            label = re.sub(r"<[^>]*>", " ", m.group(1)).strip(" ,.\n")
            for b in BOX.finditer(m.group(2)):
                out.append({"label": label, "box_norm1000": [int(g) for g in b.groups()]})
        return out
    out, label, pos = [], None, 0
    for m in BOX.finditer(answer):
        pre = re.sub(r"<[^>]*>", " ", answer[pos:m.start()]).strip(" ,.\n")
        if pre:
            label = pre
        out.append({"label": label, "box_norm1000": [int(g) for g in m.groups()]})
        pos = m.end()
    return out


def main():
    import torch                                                              # noqa: E402  (after the lock: see the docstring)
    from PIL import Image
    from transformers import AutoModel, AutoProcessor, AutoTokenizer

    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--device", default="mps")
    ap.add_argument("--mode", default="hybrid")
    ap.add_argument("--max-new-tokens", type=int, default=768)
    a = ap.parse_args()
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    empty_cache = os.environ.get("LOCATE_EMPTY_CACHE") == "1"
    dev = a.device
    dtype = torch.bfloat16 if dev in ("cuda", "mps") else torch.float32

    def sync():
        if dev == "cuda":
            torch.cuda.synchronize()
        elif dev == "mps":
            torch.mps.synchronize()

    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(a.model, trust_remote_code=True)
    proc = AutoProcessor.from_pretrained(a.model, trust_remote_code=True)
    model = AutoModel.from_pretrained(a.model, torch_dtype=dtype, trust_remote_code=True).to(dev).eval()
    sync()
    say({"ready": True, "device": dev, "load_s": round(time.time() - t0, 1)})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        rid = None
        try:
            req = json.loads(line)
            rid = req.get("id")
            img = Image.open(req["image"]).convert("RGB")
            ms = int(req.get("max_side") or 0)
            if ms and max(img.size) > ms:
                s = ms / max(img.size)
                img = img.resize((round(img.width * s), round(img.height * s)))
            q = "Locate all the instances that matches the following description: " + req["prompt"] + "."
            msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": q}]}]
            text = proc.py_apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
            images, videos = proc.process_vision_info(msgs)
            inputs = proc(text=[text], images=images, videos=videos, return_tensors="pt").to(dev)
            sync()
            t1 = time.time()
            with torch.no_grad():
                resp = model.generate(
                    pixel_values=inputs["pixel_values"].to(dtype), input_ids=inputs["input_ids"],
                    attention_mask=inputs["attention_mask"], image_grid_hws=inputs.get("image_grid_hws", None),
                    tokenizer=tok, max_new_tokens=a.max_new_tokens, use_cache=True, generation_mode=a.mode,
                    temperature=0.7, do_sample=bool(req.get("sample", False)), top_p=0.9, repetition_penalty=1.1, verbose=False)
            sync()
            dt = time.time() - t1
            answer = resp[0] if isinstance(resp, tuple) else resp
            if isinstance(answer, list):
                answer = answer[0]
            answer = str(answer)
            say({"id": rid, "ok": True, "size": list(img.size), "seconds": round(dt, 2), "answer": answer, "detections": parse(answer)})
            if empty_cache and dev == "mps":
                torch.mps.empty_cache()
        except Exception as e:                                                # noqa: BLE001  one bad frame never kills the worker
            say({"id": rid, "ok": False, "error": repr(e)[:300]})


if __name__ == "__main__":
    sys.exit(main())
