"""Built-in camera model catalogue.

One row per camera model we may shoot with. Each row says what goes on the card (slots, file systems, whether the maker lists
HFS+), which FORMAT_RULES entry reads its card (`rule`) and where evidence for each claim comes from. Evidence words are the only
three used anywhere in the rule table:  "official doc" (maker manual / spec page read), "sample file" (a real card or clip from that
camera was opened), "unverified" (knowledge or third-party only; synthetic hand-made samples count as unverified).
No real camera sample has been seen yet, so no field below may say "sample file".

Ownership is not part of the setup: a project camera is a model from this list + a name + operator, lens and cards; the serial is optional
and is read from the clips when they carry one. Units in the Assets gear cache (`gear` table, grp Cameras) are only a SHORTCUT that fills in
the serial, matched on brand/model words. Nothing per-project is ever written to Assets.
"""
from __future__ import annotations
import re
from . import db

OFFICIAL, SAMPLE, UNVERIFIED = "official doc", "sample file", "unverified"

# card/file-system facts per family. fs = what the maker says the camera formats (None = not read)
_BMD = dict(rule="bmd", slots="CFast 2.0 + SD UHS-II + USB-C external SSD", fs="exFAT or HFS+ (camera formats either)", hfs=True,
            split="BRAW and ProRes are one file per clip on exFAT/HFS+; no split documented", formats="BRAW (3:1-12:1, Q0-Q5), ProRes 422 family incl. Proxy",
            dual="no dual-slot mirror documented; records to one chosen media", ev=dict(cards=OFFICIAL, fs=OFFICIAL, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED),
            src="blackmagicdesign.com Pocket Cinema Camera tech specs")
_SONY_A = dict(rule="sony", slots="CFexpress Type A + SD (UHS-II)", fs="CFexpress A / SDXC exFAT; SDHC FAT32 (both slots must match to record)", hfs=False,
               split="XAVC S on SDHC/FAT32 splits every 4 GB (joined by PlayMemories Home); exFAT does not split", formats="XAVC S / XAVC HS / XAVC S-I (MP4)",
               dual="simultaneous slot recording only when both cards share one file system", ev=dict(cards=OFFICIAL, fs=OFFICIAL, naming=UNVERIFIED, serial=UNVERIFIED, split=OFFICIAL),
               src="helpguide.sony.net ILME-FX3 'Memory cards that can be used'")
_SONY_X = dict(rule="sony", slots="unverified for this model", fs="unverified (Sony: exFAT on SDXC/XQD/CFexpress, FAT32 on SDHC)", hfs=False, split="unverified",
               formats="XAVC-I / XAVC-L / XAVC S (MXF or MP4)", dual="unverified", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED),
               src="knowledge only; Sony help guide for this model not read")
_ARRI = dict(rule="arri", slots="unverified for this model (SxS / SXR / Codex Compact Drive by model)", fs="unverified", hfs=False, split="unverified", formats="ProRes / MXF (DNxHD) / ARRIRAW by model",
             dual="unverified", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED), src="knowledge only; ARRI manuals not read. Data rates come from ARRI's own tool in the rate library.")
_RED = dict(rule="red", slots="unverified for this model (CFast 2.0 / REDMAG / CFexpress by model)", fs="unverified", hfs=False, split="unverified; R3D clips are .RDC folders with segment files", formats="R3D (REDCODE RAW)",
            dual="unverified", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED), src="knowledge only; RED manuals not read")
_CAN_SD = dict(rule="canon", slots="2 x SD", fs="SD FAT, SDHC FAT32, SDXC exFAT (camera initialises accordingly)", hfs=False,
               split="SDHC splits the stream every ~4 GB (seamless, stream number added on proxy names); relay recording makes SEPARATE clips; double-slot clips share one name on both cards",
               formats="XF-AVC (MXF), Cinema RAW Light (CRM, SDXC only), MP4 (DCIM/xxx_mmdd/MVI_nnnn.MP4), 2K proxy to card B",
               dual="relay, double-slot, proxy, sub-recording", ev=dict(cards=OFFICIAL, fs=OFFICIAL, naming=OFFICIAL, serial=UNVERIFIED, split=OFFICIAL),
               src="Canon EOS C70 Instruction Manual fw 1.1.0.1 (gdlp01.c-wss.com)")
_CAN_CFX = dict(rule="canon", slots="CFexpress Type B + SD", fs="CFexpress and SDXC exFAT (Canon support page)", hfs=False, split="exFAT: none; SD/SDHC 4 GB splits per camera family (unverified for this model)",
                formats="XF-AVC (MXF), Cinema RAW Light (CRM), MP4", dual="unverified for this model", ev=dict(cards=OFFICIAL, fs=OFFICIAL, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED),
                src="Canon support 'memory cards verified' C500 II / C300 III; spec sheets")
_CAN_OLD = dict(rule="canon", slots="unverified for this model (CF / CFast / SD by generation)", fs="unverified", hfs=False, split="unverified; Canon XF clips keep the CONTENTS/CLIPS001 folder tree so a clip over the FAT32 limit reassembles (forum reports only)",
                formats="XF MPEG-2 / XF-AVC / MP4 / AVCHD by model", dual="unverified", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED),
                src="knowledge and forum reports only")
_GOPRO = dict(rule="gopro", slots="1 x microSD", fs="exFAT (large cards) / FAT32 (small cards) - third-party sources", hfs=False,
              split="chapters: GH01xxxx, GH02xxxx ... one take; 4 GB per chapter on FAT32, larger on exFAT (third-party)", formats="HEVC/H.264 MP4 + LRV + THM; GPMF telemetry",
              dual="n/a", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED), src="gopro.com model list read; card/naming from third-party pages")
_I360 = dict(rule="insta360", slots="1 x microSD", fs="exFAT (large cards)", hfs=False, split="X3 writes two files per take (_00_ and _10_), X4/X4 Air/X5/X6 one file with both lenses; keep .insv + .lrv pairs together",
             formats="INSV (360), LRV proxy", dual="n/a", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=OFFICIAL, serial=UNVERIFIED, split=OFFICIAL), src="onlinemanual.insta360.com X3/X4/X4 Air/X5/X6 file format pages")
_IPHONE = dict(rule="phone", slots="internal storage (no card); Pro models can record ProRes straight to a USB-C SSD", fs="APFS internal / exFAT or APFS on the USB-C SSD (third-party and Apple support text)", hfs=False,
               split="one MOV per clip; no splitting reported on APFS/exFAT", formats="HEVC / H.264 MOV or MP4, ProRes 422 HQ, Apple Log (Pro models), HDR (Dolby Vision HLG); stereo/spatial video on Pro",
               dual="n/a (single internal store)", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED),
               src="Apple support pages read for the formats; storage/naming from third-party reports. Models after the 16 Pro: names from Apple's launch pages, specs not read.",
               checks="metadata to check on the clips: com.apple.quicktime.make / model / software, codec (hevc vs prores), colour transfer (HLG / Apple Log / SDR), bit depth, frame rate (iPhone writes 24 / 30 / 60 unless told 25; variable frame rate when Cinematic or auto low-light FPS is on), resolution")
_DJI = dict(rule="dji", slots="1 x microSD (Pocket 3 / Osmo 360 / Action)", fs="exFAT (Action 5 Pro listing); FAT32 under 64 GB (DJI forum)", hfs=False, split="FAT32 4 GB limit; exFAT none",
            formats="MP4/MOV + LRF proxy + SRT", dual="n/a", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, naming=UNVERIFIED, serial=UNVERIFIED, split=UNVERIFIED), src="retailer listings and DJI forum only")


def _m(id, brand, model, fam, **over):
    d = dict(fam); d.update({k: v for k, v in over.items() if k != "ev"}); d.update(id=id, brand=brand, model=model)
    d["ev"] = dict(fam["ev"], **over.get("ev", {}))
    return d


CATALOGUE = [
    _m("bmd-pocket-6k-pro", "Blackmagic Design", "Pocket Cinema Camera 6K Pro", _BMD, match=r"pocket cinema camera 6k pro|bmpcc6k"),
    _m("sony-fx3", "Sony", "ILME-FX3 (FX3)", _SONY_A, match=r"\bfx3\b"),
    _m("sony-fx30", "Sony", "ILME-FX30 (FX30)", _SONY_A, match=r"\bfx30\b", ev=dict(cards=UNVERIFIED, fs=UNVERIFIED, split=UNVERIFIED), src="FX3 help guide used as sibling; FX30 guide not read"),
    _m("sony-fx6", "Sony", "ILME-FX6 (FX6)", _SONY_X, match=r"\bfx6\b", slots="CFexpress Type A + SD (unverified)"),
    _m("sony-fx9", "Sony", "PXW-FX9 (FX9)", _SONY_X, match=r"\bfx9\b", slots="XQD + SD (unverified)"),
    _m("sony-venice", "Sony", "VENICE / VENICE 2", _SONY_X, match=r"\bvenice\b"),
    _m("arri-alexa", "ARRI", "ALEXA / AMIRA family (Mini, Mini LF, 35, 65, AMIRA)", _ARRI, match=r"\barri\b|alexa|amira"),
    _m("red-dsmc", "RED", "DSMC2 / DSMC3 family (Komodo, Raptor, V-Raptor, Helium, Gemini)", _RED, match=r"\bred\b|komodo|raptor|helium|gemini|dragon"),
    _m("canon-r5", "Canon", "EOS R5", dict(_CAN_CFX, rule="canon-eos"), match=r"eos r5(?! ?c)", slots="CFexpress Type B + SD",
       fs="CFexpress exFAT, SDXC exFAT, SD/SDHC FAT32 (Canon support article)", split="movie files over 4 GB cannot be recorded to SD; CFexpress/SDXC record one file",
       ev=dict(cards=OFFICIAL, fs=OFFICIAL, split=OFFICIAL), src="cam.start.canon EOS R5 manual 'Compatible Cards'; Canon KB 'Formatting cards on the EOS R5'"),
    _m("canon-r5c", "Canon", "EOS R5 C", _CAN_CFX, match=r"r5 ?c", fs="CFexpress/SDXC exFAT (R5 C card list: CFexpress Type B, SDXC only)",
       ev=dict(cards=OFFICIAL, fs=UNVERIFIED), src="Canon EOS R5 C specifications PDF; file system by analogy with R5/C70, R5 C manual not read"),
    _m("canon-c70", "Canon", "EOS C70", _CAN_SD, match=r"\bc70\b"),
    _m("canon-c100", "Canon", "EOS C100 / C100 Mark II", _CAN_OLD, match=r"\bc100", slots="2 x SD (unverified)", formats="AVCHD (C100), AVCHD + MP4 (Mark II)"),
    _m("canon-c200", "Canon", "EOS C200", _CAN_OLD, match=r"\bc200\b", slots="CFast 2.0 + SD (unverified)", formats="Cinema RAW Light (CRM), MP4; proxy to SD"),
    _m("canon-c300", "Canon", "EOS C300 (Mark I)", _CAN_OLD, match=r"c300(?! ?(mark|mk))", slots="2 x CompactFlash (unverified)", formats="XF MPEG-2 (MXF) 50 Mbps"),
    _m("canon-c300-2", "Canon", "EOS C300 Mark II", _CAN_OLD, match=r"c300 ?(mark|mk) ?ii(?!i)", slots="2 x CFast 2.0 + SD", formats="XF-AVC (MXF), MP4 proxy",
       ev=dict(cards=OFFICIAL), src="Canon support 'memory cards verified (C300 Mark II)': CFast"),
    _m("canon-c300-3", "Canon", "EOS C300 Mark III", _CAN_CFX, match=r"c300 ?(mark|mk) ?iii"),
    _m("canon-c500", "Canon", "EOS C500 (Mark I)", _CAN_OLD, match=r"c500(?! ?(mark|mk))", slots="CF (HD/2K) - 4K RAW only to an external recorder (unverified)", formats="XF MPEG-2; 4K RAW external"),
    _m("canon-c500-2", "Canon", "EOS C500 Mark II", _CAN_CFX, match=r"c500 ?(mark|mk) ?ii"),
    # --- action and pocket cameras (2026-11-01: GoPro HERO6 Black to newest; names read on gopro.com, older ones are from the model history)
    *[_m("gopro-" + k, "GoPro", n, _GOPRO, match=m) for k, n, m in [
        ("hero6", "HERO6 Black", r"hero ?6"), ("hero7", "HERO7 Black", r"hero ?7"), ("hero8", "HERO8 Black", r"hero ?8"), ("hero9", "HERO9 Black", r"hero ?9"),
        ("hero10", "HERO10 Black", r"hero ?10(?! bones)"), ("hero10-bones", "HERO10 Black Bones", r"hero ?10 bones"), ("hero11", "HERO11 Black", r"hero ?11(?! black mini| mini)"),
        ("hero11-mini", "HERO11 Black Mini", r"hero ?11 (black )?mini"), ("hero12", "HERO12 Black", r"hero ?12"), ("hero13", "HERO13 Black (Creator / Ultra Wide editions)", r"hero ?13"),
        ("max", "MAX (360)", r"gopro max(?! ?2)"), ("max2", "MAX2 (360)", r"max ?2"), ("hero-2024", "HERO", r"gopro hero$"), ("lit-hero", "LIT HERO", r"lit hero")]],
    *[_m("insta360-" + k, "Insta360", n, _I360, match=m) for k, n, m in [
        ("x3", "X3", r"insta360 x3"), ("x4", "X4", r"insta360 x4(?! air)"), ("x4-air", "X4 Air", r"x4 air"), ("x5", "X5", r"insta360 x5"), ("x6", "X6", r"insta360 x6"),
        ("ace-pro", "Ace Pro", r"ace pro(?! ?2)"), ("ace-pro-2", "Ace Pro 2", r"ace pro ?2"), ("go-3s", "GO 3S", r"go ?3s?"), ("go-ultra", "GO Ultra", r"go ultra")]],
    *[_m("iphone-" + k, "Apple", n, _IPHONE, match=m) for k, n, m in [
        ("16-pro", "iPhone 16 Pro", r"iphone ?16 ?pro(?! ?max)"), ("16-pro-max", "iPhone 16 Pro Max", r"iphone ?16 ?pro ?max"),
        ("17-pro", "iPhone 17 Pro", r"iphone ?17 ?pro(?! ?max)"), ("17-pro-max", "iPhone 17 Pro Max", r"iphone ?17 ?pro ?max"),
        ("18-pro", "iPhone 18 Pro", r"iphone ?18 ?pro(?! ?max)"), ("18-pro-max", "iPhone 18 Pro Max", r"iphone ?18 ?pro ?max")]],
    _m("dji-action", "DJI", "Osmo Action (4 / 5 Pro / 6)", _DJI, match=r"osmo action"),
    _m("dji-pocket-3", "DJI", "Osmo Pocket 3", _DJI, match=r"osmo pocket"),
    _m("dji-360", "DJI", "Osmo 360", _DJI, match=r"osmo 360"),
]
for _c in CATALOGUE:
    if _c["brand"] == "Insta360" and _c["id"] not in ("insta360-x3", "insta360-x4", "insta360-x4-air", "insta360-x5", "insta360-x6"):
        _c["ev"] = dict(_c["ev"], naming=UNVERIFIED, split=UNVERIFIED)       # only X3-X6 manuals were read
    if _c["id"] == "insta360-x3":
        _c["split"] = "two files per take (_00_ and _10_ lens files) - must stay together; plus LRV proxies"


def by_id(mid):
    return next((c for c in CATALOGUE if c["id"] == mid), None)


def assets_units():
    """Assets gear-cache cameras matched to a catalogue model -> {model_id: [{'uid','code','name','serial'}]}; unmatched ones under ''. A shortcut, not a list of what we own."""
    out = {}
    for g in db.q("SELECT uid,code,name,brand,model,serial FROM gear WHERE grp='Cameras' AND (status IS NULL OR status NOT IN ('REMOVED','DEAD','NOT OWNED'))"):
        text = " ".join(filter(None, [g["brand"], g["model"], g["name"]])).lower()
        hit = next((c["id"] for c in CATALOGUE if re.search(c["match"], text)), "")
        out.setdefault(hit, []).append({k: g[k] for k in ("uid", "code", "name", "serial")})
    return out


def listing():
    units = assets_units()
    rows = [{**{k: v for k, v in c.items() if k != "match"}, "units": units.get(c["id"], [])} for c in CATALOGUE]
    return {"models": rows, "other_units": units.get("", []), "evidence_words": [OFFICIAL, SAMPLE, UNVERIFIED]}
