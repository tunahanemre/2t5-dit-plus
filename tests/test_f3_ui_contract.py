"""F3 (look, phone size, accessibility, idle power): source-level contracts for the UI files.
Browser behaviour was checked separately in headless Chromium; these keep the fixes from being undone."""
import re
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "ui"
rd = lambda n: (UI / n).read_text()


def test_checkboxes_cannot_be_squeezed():
    css = rd("app.css")
    m = re.search(r"input\[type=checkbox\],input\[type=radio\]\{([^}]*)\}", css)
    assert m and "flex:none" in m.group(1) and "min-width:13px" in m.group(1)


def test_touch_targets_are_44px_on_phone_and_touch():
    css = rd("app.css")
    assert re.search(r"@media \(max-width:760px\),\(pointer:coarse\)\{:root\{--tap:44px\}", css)


def test_links_are_styled_and_unit_headers_not_uppercased():
    css = rd("app.css")
    assert "main a:not([class])" in css and "th .u{text-transform:none}" in css
    js = rd("calc.js")
    assert "Mbit/s" in js and "<th>Mbps</th>" not in js


def test_no_red_dot_by_the_brand_and_no_left_over_rules():
    for n in ("app.css", "brand.css", "proxies.css"):
        assert ".brand::after" not in rd(n)


def test_power_saver_and_hidden_tab_pause_every_animation():
    css = rd("proxies.css")
    assert "html.powersaver *" in css and "html.tab-hidden *" in css
    assert "html.powersaver .skel" in css and "html.powersaver .ph.cur::before" in css and "html.powersaver .live i" in css


def test_live_stream_closes_when_hidden_and_slows_in_power_saver():
    js = rd("live.js")
    assert "es.close(); es = null" in js and "'/api/live/stream?hz=' + hzUsed" in js and "powersaver') ? 1 : 5" in js
    assert "hz=5" not in js


def test_link_poll_stops_when_hidden():
    js = rd("repl.js")
    assert "setInterval(poll" not in js and "document.hidden ? 0" in js


def test_dialog_and_drawer_titles_get_unique_ids():
    js = rd("kit.js")
    assert 'id="dlg-t"' not in js and 'id="drw-t"' not in js and "++uid" in js


def test_group_and_disk_fields_have_names():
    g = rd("group.js")
    for i in ("gname", "gurl", "jk", "jc", "jn", "ju"):
        assert re.search(r'<input id="%s" aria-label="[^"]+"' % i, g), i
    assert 'id="dx-q" type="search" placeholder="Search every indexed drive and card" aria-label=' in rd("drives-tab.js")      # the Drives tab search (replaces the Disks one)
    assert "::placeholder{color:var(--muted);opacity:1}" in rd("app.css")


def test_reports_time_is_readable_and_empty_cameras_have_no_header():
    js = rd("app.js")
    assert "function madeAt(" in js and "esc(madeAt(" in js
    assert "No cameras yet." in rd("project.js")      # moved here with the Project tab
