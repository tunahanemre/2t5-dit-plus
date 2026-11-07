"""Write the slate-reader test clips (and manifest.json, the ground truth) into a folder: python make_slate_fixtures.py <out dir>.
Default out dir: the sandbox /Volumes/STUDIO-SYS-01/02-AI-PROJECTS/00-SANDBOX/dit-server/slate-ocr/clips. Only synthetic clips are made here."""
from __future__ import annotations
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import slate_fixtures as F

OUT = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/slate-ocr/clips"
V = dict(w=1280, h=720)


def spec():
    """name -> (expected values or None for 'no slate', builder kwargs). Values are what the board says."""
    base = {"prod": "MOST PRODUCTION", "roll": "A003", "director": "ALI KAYA", "camera": "B", "dop": "DEMIR", "date": "08/11/2026"}
    def vals(scene, shot, take, **kw):
        return {**base, "scene": scene, "shot": shot, "take": take, **kw}
    P = {}
    P["en_marker"] = (vals("12A", "3", "4"), dict(board=dict(lang="en", hand="marker"), head=(1.5, 5.5)))
    P["en_marker_inline"] = (vals("9", "2", "6"), dict(board=dict(lang="en", hand="marker", layout="inline"), head=(1.0, 5.0)))
    P["en_chalk"] = (vals("7", "2B", "11", camera="A"), dict(board=dict(lang="en", hand="chalk", dark=True), head=(2.0, 6.0)))
    P["en_short_labels"] = (vals("31", "1", "2"), dict(board=dict(lang="en_short", hand="typewriter"), head=(1.5, 5.5)))
    P["en_hand_bradley"] = (vals("104", "5C", "3"), dict(board=dict(lang="en", hand="hand"), head=(1.5, 5.5)))
    P["tr_hand"] = (vals("5B", "1", "3"), dict(board=dict(lang="tr", hand="hand"), head=(1.5, 5.5)))
    P["tr_marker"] = (vals("22", "4", "7"), dict(board=dict(lang="tr", hand="marker", layout="inline"), head=(1.5, 5.5)))
    P["en_tilted_far"] = (vals("18", "3", "5"), dict(board=dict(lang="en", hand="marker", tilt=6), head=(1.5, 5.5), scale=0.55))
    P["digital_tc"] = ({"scene": "14", "shot": "2B", "take": "5", "roll": "A011", "camera": "A"}, dict(digital=True, head=(1.5, 5.5)))
    P["tail_upside_down"] = (vals("8", "6", "2"), dict(board=dict(lang="en", hand="marker"), tail=(19.0, 22.5), upside=True))
    P["head_and_tail"] = (vals("15", "1", "9"), dict(board=dict(lang="en", hand="marker"), head=(1.5, 5.5), tail=(19.0, 22.5), upside=True))
    P["prores_head"] = (vals("27", "2", "1"), dict(board=dict(lang="en", hand="marker"), head=(1.5, 5.5), codec="prores"))
    P["long_clip_60s"] = (vals("3", "1", "12"), dict(board=dict(lang="en", hand="marker"), head=(2.0, 6.0), dur=60))
    P["no_slate_plain"] = (None, dict())
    P["no_slate_decoys"] = (None, dict(decoy=[("TAKE YOUR TIME", 2, 5), ("PLAN THE DATE", 6, 9), ("SCENE OF THE CRIME", 10, 13), ("ROLL CALL", 14, 17), ("SAHNE ARKASI", 18, 21)]))
    P["no_slate_single_words"] = (None, dict(decoy=[("TAKE 5", 2, 5), ("CAM 2", 7, 10), ("SHOT 3", 12, 15), ("12:00  25.12.2026", 17, 20)]))
    return P


def build(out=OUT, only=None):
    os.makedirs(out, exist_ok=True)
    man = {}
    for name, (vals, kw) in spec().items():
        if only and name not in only:
            continue
        p = os.path.join(out, name + (".mov" if kw.get("codec") == "prores" else ".mp4"))
        if not os.path.exists(p):
            def img():
                im = F.digital(vals) if kw.get("digital") else F.board(vals, **kw["board"])
                if kw.get("scale"):
                    im = im.resize((int(im.width * kw["scale"]), int(im.height * kw["scale"])))
                return im
            head = (img(), *kw["head"]) if kw.get("head") else None
            tail = (img(), *kw["tail"]) if kw.get("tail") else None
            F.make_clip(p, dur=kw.get("dur", 24.0), head=head, tail=tail, upside_down_tail=kw.get("upside", False), decoy=kw.get("decoy"), codec=kw.get("codec", "h264"), boards_dir=os.path.join(out, "_boards"), **V)
        man[os.path.basename(p)] = vals
    json.dump(man, open(os.path.join(out, "manifest.json"), "w"), indent=1)
    return man


REAL = __import__("tempfile").gettempdir() + "/dit-sandbox/dit-server/slate-ocr/real"
# Real photographs of clapperboards (Wikimedia Commons, free licences, see real/LICENSES.txt), each held in front of the lens for 4 s.
# Truth is what the board says as read by eye; None = not on the board / not readable by eye.
REAL_TRUTH = {
    "black_thursday.jpg": {"scene": "73/74", "shot": None, "take": "A"},      # handwritten red marker, Polish film
    "wooden_pd.jpg": {"scene": "2B", "shot": None, "take": "4"},               # chalk on a black wooden board (the take is a 4)
    "o2_film_2008.jpg": {"scene": "1", "shot": None, "take": "12"},            # vertical labels, LED timecode
}


def build_real(out=None, src=REAL):
    from PIL import Image
    out = out or os.path.join(os.path.dirname(OUT), "real-clips")
    os.makedirs(out, exist_ok=True)
    man = {}
    for jpg, truth in REAL_TRUTH.items():
        p = os.path.join(out, "real_" + os.path.splitext(jpg)[0] + ".mp4")
        if not os.path.exists(p):
            F.make_clip(p, dur=14.0, head=(Image.open(os.path.join(src, jpg)).convert("RGB"), 1.5, 5.5), boards_dir=os.path.join(out, "_boards"), **V)
        man[os.path.basename(p)] = truth
    json.dump(man, open(os.path.join(out, "manifest.json"), "w"), indent=1)
    return man


if __name__ == "__main__":
    print(len(build(sys.argv[1] if len(sys.argv) > 1 else OUT)), "clips")
    if os.path.isdir(REAL):
        print(len(build_real()), "real-photo clips")
