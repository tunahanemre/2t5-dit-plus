"""Player false-colour curve choice (ui/player-gl.js), run in node: a RAW clip is measured on its Rec.709 decode, GP-Log is not read with the Flat curve, and the
solo Finder switch / no-frame-request source rules are present. No browser, no disk image."""
import json, os, shutil, subprocess
import pytest

UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ui")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE, reason="node is not installed")


def run(js):
    src = open(os.path.join(UI, "player-gl.js")).read() + "\n" + js
    r = subprocess.run([NODE, "-e", src], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_raw_clip_is_measured_as_rec709_not_as_its_camera_log():
    out = run("""
      const raw = DITGL.curveFor({ camera_log: 'RED Log3G10', view_lut_baked: true });
      const log = DITGL.curveFor({ camera_log: 'LogC3', view_lut_baked: false });
      // Rec.709 code of 18% grey is 0.409: it must read as middle grey (0 stops) on the curve a RAW clip gets
      const grey = DITGL.stopsOf(raw.i, 0.409);
      console.log(JSON.stringify({ raw: raw.label, rawI: raw.i, log: log.label, grey }));""")
    assert out["rawI"] == 0 and "Rec.709" in out["raw"] and out["log"] == "LogC3"
    assert abs(out["grey"]) < 0.1, out


def test_gp_log_is_not_read_with_the_flat_curve():
    out = run("""console.log(JSON.stringify({ a: DITGL.curveOf('GoPro GP-Log'), b: DITGL.curveOf('GoPro Flat'), c: DITGL.curveOf('Flat') }));""")
    assert out["a"].get("unknown") is True
    assert out["b"]["label"] == "GoPro Flat" and out["c"]["label"] == "GoPro Flat"


def test_player_asks_no_frames_for_a_clip_on_the_other_mac_and_solo_shows_the_finder_note():
    pj = open(os.path.join(UI, "player.js")).read()
    assert "p.noStill" in pj and "if (p.noStill) { p.stillMissing = true;" in pj
    assert "!bar || p.noStill" in pj                                       # the hover preview is off too
    assert "G.curveFor(i)" in pj
    sj = open(os.path.join(UI, "solo.js")).read()
    assert "r.note" in sj and "fo.note" in sj
