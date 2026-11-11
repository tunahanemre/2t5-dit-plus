"""fix/known-failures (2026-11-11). A clip whose file says it is already Rec.709 (a GoPro HERO8 in its standard profile, transfer bt709) needs no LUT: the Player and the proxies page
must say THAT, not 'No LUT was picked' / 'The LUT for this clip could not be found'. The play document carries `rec709` for it."""
from dit import luts


def test_a_bt709_clip_with_no_log_is_rec709():
    tech = {"transfer": "bt709", "codec": "h264", "camera": "GoPro AVC encoder"}
    log, basis = luts.detect_log(tech, "ffmpeg", None)
    assert log is None and luts.lut_ref(log) is None                       # no LUT is picked, as before
    assert luts.is_rec709(tech, log, False) is True                         # but the clip is known to be a normal display picture


def test_other_transfers_and_logs_are_not_called_rec709():
    assert luts.is_rec709({"transfer": "bt709"}, "S-Log3", False) is False   # a detected log is never Rec.709, whatever the tag says
    assert luts.is_rec709({"transfer": "bt709"}, None, True) is False        # RAW already converted by the decoder says "baked", not Rec.709
    assert luts.is_rec709({"transfer": "arib-std-b67"}, "HLG", False) is False
    assert luts.is_rec709({"transfer": "smpte2084"}, None, False) is False   # PQ is HDR
    assert luts.is_rec709({}, None, False) is False                          # no tag proves nothing
    assert luts.is_rec709(None, None, False) is False


def test_srgb_and_bt601_tags_count_as_display_pictures():
    for t in ("smpte170m", "bt470bg", "iec61966-2-1", "BT709"):
        assert luts.is_rec709({"transfer": t}, None, False) is True, t


def test_the_player_page_texts_name_the_rec709_case():
    import os
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pj = open(os.path.join(root, "ui", "player.js")).read()
    px = open(os.path.join(root, "ui", "proxies.js")).read()
    assert "p.rec709 = !!(p.info && p.info.rec709)" in pj and "already Rec.709 (the file says so), so it needs no LUT" in pj
    assert "D.rec709 = !!j.rec709" in px and "already Rec.709 (the file says so), so it needs no LUT" in px
