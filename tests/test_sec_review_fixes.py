"""sec-2 page cookie on index forget/restore + logo routes, sec-3 SVG logo filter, sec-4 logo folder cap."""
import base64, os
import pytest
import server
from dit import logos, db


@pytest.mark.parametrize("path", ["/api/index/forget", "/api/index/restore", "/api/report/logo", "/api/report/logo/drop"])
def test_sec2_these_routes_need_the_page_cookie(path):
    assert server._page_path(path)


def _svg(body):
    return b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="10" height="10">' + body + b"</svg>"


@pytest.mark.parametrize("body", [
    b'<rect width="1" height="1"/>',
    b'<defs><linearGradient id="g"/></defs><rect fill="url(#g)" width="1" height="1"/><use xlink:href="#g"/>',
    b'<image href="data:image/png;base64,AAAA"/>',
])
def test_sec3_a_plain_svg_is_accepted(body):
    assert logos._kind(_svg(body)) == "svg"


@pytest.mark.parametrize("body", [
    b'<script>alert(1)</script>', b'<rect onclick="x()" width="1" height="1"/>', b'<image href="x" onerror="y()"/>', b'<a href="javascript:alert(1)"><rect/></a>',
    b'<iframe src="http://evil/"/>', b'<image href="http://evil.example/p.png"/>', b'<rect ONLOAD="x"/>', b'<foreignObject/>', b'<rect style="fill:url(http://e/x)"/>',
    b'<use xlink:href="http://evil/x.svg#a"/>',
])
def test_sec3_an_svg_that_can_act_or_load_from_outside_is_refused(body):
    assert logos._kind(_svg(body)) is None


def test_sec4_the_logo_folder_is_capped(w, monkeypatch):
    monkeypatch.setattr(logos, "MAX_FILES", 3)
    def png(i):
        return base64.b64encode(b"\x89PNG\r\n\x1a\n" + bytes([i]) * 20).decode()
    for i in range(3):
        logos.add("l%d" % i, png(i))
        logos.drop(logos.listing()[-1]["path"])                       # taken off the list, file stays
    with pytest.raises(ValueError, match="folder is full"):
        logos.add("l9", png(9))
    assert len(os.listdir(logos._dir())) == 3
