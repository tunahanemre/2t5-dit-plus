"""Names and notes come from the card: an EDL line can not be forged, an XML file always parses and encodes, a CSV cell can not become a formula."""
import csv, io
import xml.etree.ElementTree as ET
import pytest
from dit import nle, csvout


def _item(**kw):
    i = {"fps": 25.0, "drop": False, "dur_frames": 50, "tc_frames": 90000, "reel": "A001", "roll": "A001", "name": "A001C001", "card": "A001", "camera": "Cam A", "raw_path": "/v/a.mov", "path": "/v/a.mov",
         "file": "a.mov", "scene": "1", "shot": "A", "take": "1", "circled": False, "notes": "", "keywords": [], "mc": None, "links": []}
    i.update(kw)
    return i


def _link(**kw):
    l = {"seg": (0.0, 2.0), "a_start_s": 0, "a_at_v0": 0, "rate": 48000, "name": "snd.wav", "path": "/v/snd.wav", "lane": 1, "recorder": "MixPre", "method": "timecode", "offset_frames": 0.0,
         "ch_on": [True], "ch_names": ["Boom"], "tape": "R1"}
    l.update(kw)
    return l


def _events(b):
    return [ln for ln in b.decode().splitlines() if ln[:3].isdigit()]


def test_a_forged_edl_event_in_a_file_name_or_note_is_not_an_event():
    clean = nle.edl({"Day 1": [_item(links=[_link()])]})
    n_real = len(_events(clean))
    assert n_real == 2
    evil_name = "a.mov\n002  FAKE V     C        01:00:00:00 01:00:02:00 01:00:00:00 01:00:02:00"
    evil_note = "x\r\n* COMMENT: injected\r\n003 EVIL V C 00:00:00:00 00:00:01:00 00:00:00:00 00:00:01:00"
    out = nle.edl({"Day 1\n004 DAYEVIL": [_item(file=evil_name, notes=evil_note, scene="1\n005 S", shot="A\r006", take="1 007 T", camera="C\n008",
                                              links=[_link(name="s.wav\n009 SNDEVIL", recorder="R\n010", method="tc\n011", ch_names=["Boom\n012 TRK"])])]})
    ev = _events(out)
    assert len(ev) == n_real, ev
    assert [e.split()[0] for e in ev] == ["001", "002"]
    text = out.decode()
    assert "\r" not in text and " " not in text
    assert not any(ln.startswith(("002  FAKE", "003", "004", "005", "006", "007", "008", "009", "010", "011", "012")) for ln in text.splitlines())
    assert all(ln.startswith(("TITLE:", "FCM:", "* ", "00")) or not ln for ln in text.splitlines()), text


def test_edl_text_replaces_every_control_format_and_separator_character():
    assert nle._edl_text("a\nb\rc\td\x00e​f g h\ud800i") == "a b c d e f g h i"
    assert nle._edl_text(None) == "" and nle._edl_text(5) == "5" and nle._edl_text("Ünï ok") == "Ünï ok"


def test_xml_with_hostile_text_always_parses_and_encodes():
    root = ET.Element("xmeml", {"v\u0001": "x"}) if False else ET.Element("xmeml")
    root.set("name", "a\x00b\x1fc￾d\ud800e")
    e = ET.SubElement(root, "name"); e.text = "clip\x01\x0b\x0c\x1f\ud83d name ￾￿"
    e.tail = "t\x02"
    ok = ET.SubElement(root, "n"); ok.text = "tab\tnl\nstay ü"
    data = nle._xml(root, "<!DOCTYPE xmeml>")                  # no UnicodeEncodeError for the lone surrogate
    back = ET.fromstring(data.split(b"\n", 2)[2])
    assert back.get("name") == "abcde"
    assert back.find("name").text == "clip name "
    assert back.find("n").text == "tab\tnl\nstay ü"


def test_the_aaf_names_are_cleaned_too():
    assert nle._xml_text("a\x00b\ud800") == "ab" and nle._xml_text("") == "" and nle._xml_text(None) is None


@pytest.mark.parametrize("cell,shown", [("=HYPERLINK(\"http://x\",\"y\")", "'=HYPERLINK"), ("+cmd|' /C calc'!A0", "'+cmd"), ("@SUM(A1)", "'@SUM"), ("-1+1", "'-1+1"), ("\t=1", "'\t=1"), ("\r=1", "'\r=1")])
def test_a_formula_in_a_text_cell_gets_the_apostrophe(cell, shown):
    assert csvout.safe_cell(cell).startswith(shown)


def test_the_lone_dash_placeholder_stays_a_dash_but_other_dash_text_does_not():
    assert csvout.safe_cell("-") == "-"
    assert csvout.safe_cell("--") == "'--" and csvout.safe_cell("-A") == "'-A" and csvout.safe_cell(" -") == " -" and csvout.safe_cell("-\t") == "'-\t"
    assert csvout.safe_row(["-", "=1+1", "x"]) == ["-", "'=1+1", "x"]


def test_real_numbers_and_plain_number_text_stay_numbers():
    assert csvout.safe_cell(-2) == -2 and csvout.safe_cell(-2.5) == -2.5 and csvout.safe_cell(None) is None
    assert csvout.safe_cell("-2") == "-2" and csvout.safe_cell("+1.5") == "+1.5" and csvout.safe_cell("-0,5") == "-0,5"
    assert csvout.safe_cell("01:00:00:00") == "01:00:00:00" and csvout.safe_cell("") == ""


def test_render_quotes_and_neutralizes_text_cells_only():
    out = csvout.render(["Name", "Offset"], [["=cmd()", -2], ["@x", "-3"]], {"sep": ","}).decode().splitlines()
    assert out[1] == "\"'=cmd()\",\"-2\"" and out[2] == "\"'@x\",\"-3\""


def test_the_report_csv_writer_neutralizes_cells():
    b = io.StringIO()
    csvout.safe_writer(csv.writer(b)).writerow(["=1+1", "ok", -4, "+x"])
    assert b.getvalue().strip() == "'=1+1,ok,-4,'+x"


def test_render_csv_of_a_report_document_is_neutralized():
    from dit import reports
    doc = {"sections": [{"h": "=Head", "table": {"cols": ["Name", "N"], "rows": [["=HYPERLINK(1)", -2]]}, "paras": ["@para"]}]}
    out = reports.render_csv(doc).decode()
    assert "'=Head" in out and "'=HYPERLINK(1)" in out and "'@para" in out and ",-2" in out
