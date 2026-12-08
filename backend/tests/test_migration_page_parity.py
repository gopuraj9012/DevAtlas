"""Migration assistant phase 5.6: page parity for Web Forms (normalised HTML) and screenshot diffs."""
import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image, ImageDraw

from migration_assistant import parity, screens

OLD = """<!DOCTYPE html><html><head><title>Contact</title>
<script src="/WebResource.axd?d=abc123&amp;t=638000"></script></head><body>
<form method="post" action="./Contact.aspx" id="form1" onsubmit="javascript:return WebForm_OnSubmit();">
<div class="aspNetHidden">
<input type="hidden" name="__EVENTTARGET" id="__EVENTTARGET" value="" />
<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="/wEPDwUKMTY1NDU2MTA1MmRk" />
</div>
<script type="text/javascript">
//<![CDATA[
var theForm = document.forms['form1'];
function __doPostBack(eventTarget, eventArgument) { theForm.submit(); }
//]]>
</script>
<h1>Contact us</h1>
<label for="ctl00_MainContent_txtName">Name</label>
<input name="ctl00$MainContent$txtName" type="text" id="ctl00_MainContent_txtName" class="box" />
<span id="ctl00_MainContent_lblMsg">Hello</span>
<a id="ctl00_MainContent_lnkMore" href="javascript:__doPostBack('ctl00$MainContent$lnkMore','')">More</a>
<input type="submit" name="ctl00$MainContent$btnSend" value="Send" onclick="javascript:WebForm_DoPostBackWithOptions(new WebForm_PostBackOptions(&quot;x&quot;))" id="ctl00_MainContent_btnSend" />
<script>window.analytics = 1;</script>
<div class="aspNetHidden"><input type="hidden" name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="/wEdAAOk" /></div>
</form></body></html>"""

NEW = """<!DOCTYPE html><html><head><title>Contact</title></head><body>
<form method="post">
<h1>Contact us</h1>
<label for="TxtName">Name</label>
<input name="TxtName" type="text" class="box" />
<span>Hello</span>
<a href="javascript:__doPostBack('lnkMore','')">More</a>
<input type="submit" name="BtnSend" value="Send" />
<script>window.analytics = 1;</script>
<input type="hidden" name="__DEVATLASSTATE" value="CfDJ8abc" /><input name="__RequestVerificationToken" type="hidden" value="CfDJ8xyz" />
</form></body></html>"""


def _side(body):
    return {"status": 200, "headers": {"Content-Type": "text/html"}, "content_type": "text/html", "body": body}


def test_webforms_plumbing_is_left_out():
    norm = parity.Normaliser(None)
    res = parity.compare(_side(OLD), _side(NEW), norm)
    assert res["webforms"] and res["equal"], res["diffs"]
    tokens = norm.html(OLD, True)
    assert not any("__VIEWSTATE" in t or "WebResource" in t or "__doPostBack" in t or "ctl00" in t for t in tokens)
    assert '<input class="box" name="txtname" type="text">' in tokens and "<script>" in tokens and "window.analytics = 1;" in tokens


def test_webforms_still_finds_real_differences():
    norm = parity.Normaliser(None)
    res = parity.compare(_side(OLD), _side(NEW.replace("<span>Hello</span>", "<span>Hi</span>").replace('class="box"', 'class="field"')), norm)
    assert not res["equal"] and res["checks"]["body"] is False
    assert "Hello" in res["diffs"][0]["diff"] and "Hi" in res["diffs"][0]["diff"]


def test_webforms_rule_auto_on_off():
    mvc_old = '<html><body><input id="Name" name="Name"><span id="a">x</span></body></html>'
    mvc_new = '<html><body><input id="NameX" name="Name"><span id="a">x</span></body></html>'
    assert not parity.compare(_side(mvc_old), _side(mvc_new), parity.Normaliser(None))["equal"]           # auto: not a Web Forms page, ids count
    assert parity.compare(_side(mvc_old), _side(mvc_new), parity.Normaliser({"webforms": "on"}))["equal"]
    assert not parity.compare(_side(OLD), _side(NEW), parity.Normaliser({"webforms": "off"}))["equal"]
    r = parity.clean_rules({"webforms": "bogus", "visual_tolerance": 99})
    assert r["webforms"] == "auto" and r["visual_tolerance"] == 50.0


def _png(draw=None, size=(200, 150)) -> bytes:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    d.rectangle((10, 10, 60, 40), fill=(30, 60, 200))
    if draw:
        draw(d)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_screenshot_compare():
    same = screens.compare(_png(), _png())
    assert same["changed_pct"] == 0 and same["box"] is None and same["size"] == [200, 150]
    moved = screens.compare(_png(), _png(lambda d: d.rectangle((100, 80, 149, 109), fill=(200, 0, 0))))
    assert moved["box"] == [100, 80, 150, 110] and moved["changed_pct"] == round(100 * 50 * 30 / (200 * 150), 3)
    taller = screens.compare(_png(), _png(size=(200, 300)))
    assert taller["size"] == [200, 300] and taller["changed_pct"] == 0          # padding is white, as is the new page's extra space
    for k in ("old", "new", "diff"):
        assert Image.open(io.BytesIO(moved[k])).format == "JPEG"


def test_add_visual():
    res = {"equal": True, "checks": {"status": True, "body": True}, "diffs": []}
    parity.add_visual(res, {"changed_pct": 3.5, "box": [0, 0, 10, 10]}, 1.0)
    assert res["equal"] is False and res["checks"]["visual"] is False and "3.5% of pixels differ" in res["diffs"][0]["detail"]
    res = {"equal": True, "checks": {"body": True}, "diffs": []}
    parity.add_visual(res, {"error": "old app: timeout"}, 1.0)
    assert res["equal"] is True and res["checks"]["visual"] is None


def _serve(pages):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = pages.get(self.path, "missing").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


@pytest.mark.skipif(screens.available() is None, reason="no browser for screenshots on this machine")
def test_capture_with_the_local_browser():
    page = '<html><body style="margin:0;font:32px sans-serif;background:#fff"><h1 style="margin:20px">Contact us</h1>{x}</body></html>'
    srv, url = _serve({"/a": page.format(x=""), "/b": page.format(x='<div style="height:300px;background:#c00"></div>')})
    try:
        a, err = screens.capture(url + "/a", 800, 600)
        assert err is None and Image.open(io.BytesIO(a)).size[0] == 800
        a2, _ = screens.capture(url + "/a", 800, 600)
        b, _ = screens.capture(url + "/b", 800, 600)
    finally:
        srv.shutdown()
    assert screens.compare(a, a2)["changed_pct"] < 0.5
    diff = screens.compare(a, b)
    assert diff["changed_pct"] > 30 and diff["box"][1] < 200
