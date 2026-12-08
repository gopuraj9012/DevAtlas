"""Migration assistant phase 4.3: replay recorded requests against the old and new app and compare (normaliser, compare, API)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from migration_assistant import parity, recorder, screens

H = "headers"
FIXTURE = Path(__file__).parent / "fixtures" / "shop_net48"


# ------------------------------------------------------------------ normaliser and compare

def test_clean_rules_and_targets(monkeypatch):
    r = parity.clean_rules({"threshold": 20, "compare_headers": [" Content-Type ", ""]})
    assert r["threshold"] == 50 and r["compare_headers"] == ["Content-Type"] and r["body_patterns"] == parity.DEFAULT_RULES["body_patterns"]
    assert parity.clean_rules(None)["threshold"] == 95
    monkeypatch.delenv("PARITY_ALLOWED_HOSTS", raising=False)
    for ok in ("http://localhost:5090", "https://127.0.0.1", "http://[::1]:80", "http://app.localhost", None, ""):
        assert parity.check_target(ok) is None, ok
    for bad in ("http://example.com", "ftp://localhost", "http://user:pw@localhost", "http://10.0.0.5"):
        assert parity.check_target(bad), bad
    monkeypatch.setenv("PARITY_ALLOWED_HOSTS", "staging.contoso.local, 10.0.0.5")
    assert parity.check_target("http://10.0.0.5:8080") is None and parity.check_target("https://Staging.Contoso.Local") is None


def test_html_is_compared_as_tokens():
    n = parity.Normaliser(None)
    a = """<!DOCTYPE html><html><head><link href="/Content/site.css?v=abc123XYZ" rel="stylesheet"/></head>
<body><form action="/Home/Save"><input name="__RequestVerificationToken" type="hidden" value="AAA111" /></form>
<p class='x'  id="y">Hello   world</p><footer>© 2025 Contoso, 12/06/2026 10:00 AM, 6f9619ff-8b86-d011-b42d-00c04fc964ff</footer>
<script id="__browserLink_initializationData">var x = 1;</script></body></html>"""
    b = """<!DOCTYPE html><html><head><link rel="stylesheet" href="/Content/Site.css?v=zz99yy88"></head>
<body><form action="/home/save"><input type="hidden" name="__RequestVerificationToken" value="BBB222"></form>
<p id="y" class="x">Hello world</p><footer>© 2026 Contoso, 1/2/2027 3:04 PM, 00000000-0000-0000-0000-000000000000</footer></body></html>"""
    assert n.body(a, "text/html") == n.body(b, "text/html")
    c = b.replace("Hello world", "Hello there")
    res = parity.compare({"status": 200, "headers": {"Content-Type": "text/html; charset=utf-8"}, "body": a, "content_type": "text/html"},
                         {"status": 200, "headers": {"content-type": "text/html"}, "body": c, "content_type": "text/html"}, n)
    assert not res["equal"] and res["checks"] == {"status": True, "headers": True, "body": False}
    assert "+Hello there" in res["diffs"][0]["diff"] and "-Hello world" in res["diffs"][0]["diff"]


def test_json_compare_headers_sql_and_errors():
    n = parity.Normaliser({"ignore_json_paths": ["$.traceId", "$.items[].updated"]})
    old = {"status": 200, "content_type": "application/json", "headers": {"Content-Type": "application/json", "Location": "http://old:1/x"},
           "body": json.dumps({"b": 1, "a": [{"id": 1, "updated": "x"}], "items": [{"updated": 1}], "traceId": "t1"})}
    new = {"status": 200, "content_type": "application/json", "headers": {"Content-Type": "application/json; charset=utf-8", "Location": "http://new:2/x"},
           "body": json.dumps({"traceId": "t2", "items": [{"updated": 2}], "a": [{"updated": "x", "id": 1}], "b": 1})}
    assert parity.compare(old, new, n)["equal"]
    new2 = {**new, "status": 201, "body": json.dumps({"b": 2, "a": [], "items": [], "traceId": 0, "c": 1})}
    res = parity.compare(old, new2, n, {"old": ["orders"], "new": ["orders", "audit"]})
    assert res["checks"] == {"status": False, "headers": True, "body": False, "sql": False}
    details = " | ".join(d["detail"] for d in res["diffs"])
    assert "200 → 201" in details and "$.b: 1 → 2" in details and "$.c: only in new" in details and "new only: audit" in details
    assert parity.compare(old, {"error": "ConnectError: refused"}, n) == {"equal": False, "checks": {"status": False},
                                                                          "diffs": [{"check": "status", "detail": "new app did not answer: ConnectError: refused"}]}
    cut = parity.compare({**old, "truncated": True}, new, n)
    assert cut["checks"]["body"] is None and not cut["equal"]
    assert parity.compare({"status": 200, "hash": "a"}, {"status": 200, "hash": "a"}, n)["equal"]


def test_replay_headers_drop_hop_and_masked_values():
    rec = {"request": {"headers": {"Host": "x", "Cookie": "***", "Accept": "text/html", "X-Api": "***", "Accept-Encoding": "gzip"}}}
    assert parity.replay_headers(rec) == {"Accept": "text/html"}
    a = {"method": "GET", "path": "/a", "query": "?x=1", "request": {}}
    assert parity.request_key(a) == parity.request_key(dict(a)) != parity.request_key({**a, "query": "?x=2"})


# ------------------------------------------------------------------ the replay API against two little local apps

def _app(pages: dict[str, tuple[int, str, str]]):
    class Handler(BaseHTTPRequestHandler):
        def _go(self):
            status, ct, body = pages.get(self.path, (404, "text/plain", "missing"))
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        do_GET = do_POST = do_HEAD = _go

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def _texts(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8-sig") for p in root.rglob("*")
            if p.is_file() and p.suffix.lower() in (".cs", ".csproj", ".config", ".sln", ".cshtml", ".asax")}


@pytest.fixture(scope="module")
def par_ctx(client, maintainer, db):
    files = _texts(FIXTURE)
    r = client.post("/api/ingest", json={"files": [{"path": k, "content": v} for k, v in files.items()]}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = next(p["slug"] for p in r.json()["projects"] if p["name"] == "Shop.Web")
    plan = client.post("/api/migration/plans", json={"project": slug}, **{H: maintainer[H]}).json()
    assert client.post(f"/api/migration/plans/{plan['id']}/generate", json={}, **{H: maintainer[H]}).status_code == 200
    page = "<html><body><h1>Shop</h1><p>Today is 12/06/2026</p></body></html>"
    old_srv, old_url = _app({"/": (200, "text/html; charset=utf-8", page), "/Home/Index/7": (200, "application/json", '{"id": 7, "name": "jane@contoso.com"}')})
    new_srv, new_url = _app({"/": (200, "text/html", page.replace("12/06/2026", "1/1/2027")), "/Home/Index/7": (200, "application/json", '{"id": 8, "name": "jane@contoso.com"}')})
    yield {"plan": plan, "old": old_url, "new": new_url}
    old_srv.shutdown()
    new_srv.shutdown()
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
    for coll in ("migration_plans", "migration_items", "transformation_runs", "parity_recordings", "parity_replays", "parity_results", "parity_sql", "parity_screens"):
        db[coll].delete_many({})


def _line(side, method, path, rid, body, ct="text/html", **extra):
    return json.dumps({"v": 1, "id": rid, "side": side, "at": "2026-12-06T10:00:00Z", "method": method, "path": path, "status": 200, "duration_ms": 2,
                       "request": {"headers": {"Accept": "*/*"}}, "response": {"headers": {"Content-Type": ct}, "content_type": ct, "size": len(body), "body": body},
                       **extra})


def _wait(client, rid, headers, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        r = client.get(f"/api/migration/parity/replays/{rid}", headers=headers).json()
        if r["status"] in ("succeeded", "failed"):
            return r
        time.sleep(0.2)
    raise AssertionError("replay did not finish")


def test_parity_settings_and_replays(client, maintainer, member, par_ctx, monkeypatch):
    monkeypatch.delenv("PARITY_ALLOWED_HOSTS", raising=False)
    pid = par_ctx["plan"]["id"]
    s = client.get(f"/api/migration/plans/{pid}/parity/settings", **{H: member[H]}).json()
    assert s["old_url"] is None and s["rules"] == parity.DEFAULT_RULES
    assert client.post(f"/api/migration/plans/{pid}/parity/replays", json={}, **{H: maintainer[H]}).status_code == 400   # no new URL yet
    put = lambda body, who=maintainer: client.put(f"/api/migration/plans/{pid}/parity/settings", json=body, **{H: who[H]})  # noqa: E731
    assert put({"old_url": par_ctx["old"], "new_url": par_ctx["new"]}, member).status_code == 403
    assert put({"old_url": "http://example.com", "new_url": par_ctx["new"]}).status_code == 400
    assert put({"new_url": par_ctx["new"], "rules": {"body_patterns": ["(bad"]}}).status_code == 400
    r = put({"old_url": par_ctx["old"], "new_url": par_ctx["new"]})
    assert r.status_code == 200 and r.json()["new_url"] == par_ctx["new"]
    assert client.post(f"/api/migration/plans/{pid}/parity/replays", json={}, **{H: maintainer[H]}).status_code == 400   # nothing recorded

    items = client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json()
    home = next(i for i in items if i["kind"] == "entry_point" and i["title"].startswith("HomeController.Index"))
    route = {"route": {"controller": "Home", "action": "Index"}}
    lines = [_line("new", "GET", "/", "n1", "x", **route),
             _line("old", "GET", "/", "o1", "<html><body><h1>Shop</h1><p>Today is 12/06/2026</p></body></html>"),
             _line("old", "GET", "/", "o1b", "dup"),                             # same request again: replayed once
             _line("old", "GET", "/Home/Index/7", "o2", '{"id": 7, "name": "jane@contoso.com"}', "application/json"),
             _line("old", "POST", "/Home/Index/7", "o3", "{}", "application/json")]
    assert client.post(f"/api/migration/plans/{pid}/recordings", json={"content": "\n".join(lines)}, **{H: maintainer[H]}).status_code == 200

    # live: old vs new
    assert client.post(f"/api/migration/plans/{pid}/parity/replays", json={}, **{H: member[H]}).status_code == 403
    st = client.post(f"/api/migration/plans/{pid}/parity/replays", json={}, **{H: maintainer[H]})
    assert st.status_code == 200, st.text
    d = _wait(client, st.json()["id"], maintainer[H])
    assert d["status"] == "succeeded" and d["mode"] == "live" and d["requests"] == 2 and (d["equal"], d["total"]) == (1, 2)
    row = next(g for g in d["routes"] if g["entry_id"] == home["entry_id"])
    assert row["score"] == 50.0 and not row["green"] and row["failed_checks"] == {"body": 1}
    res = client.get(f"/api/migration/plans/{pid}/parity?replay_id={d['id']}&route={home['entry_id']}", **{H: member[H]}).json()
    bad = next(x for x in res if not x["equal"])
    assert bad["request"]["path"] == "/Home/Index/7" and "$.id: 7 → 8" in bad["diffs"][0]["detail"]
    full = client.get(f"/api/migration/parity/results/{bad['id']}", **{H: member[H]}).json()
    assert "jane@contoso.com" not in full["old"]["body"] and recorder.MASK in full["new"]["body"]   # excerpts are masked like recordings
    assert client.get(f"/api/migration/plans/{pid}", **{H: member[H]}).json()["counts"]["parity"] == 2

    # unsafe methods only when asked; recorded mode without an old URL
    assert put({"old_url": "", "new_url": par_ctx["new"]}).status_code == 200
    d2 = _wait(client, client.post(f"/api/migration/plans/{pid}/parity/replays", json={"include_unsafe": True}, **{H: maintainer[H]}).json()["id"], maintainer[H])
    assert d2["mode"] == "recorded" and d2["requests"] == 3 and d2["status"] == "succeeded"
    assert [r["id"] for r in client.get(f"/api/migration/plans/{pid}/parity/replays", **{H: member[H]}).json()] == [d2["id"], d["id"]]


@pytest.mark.skipif(screens.available() is None, reason="no browser for screenshots on this machine")
def test_replay_with_screenshots(client, maintainer, member, par_ctx, monkeypatch):
    """5.6: GET pages answering HTML on both sides are also drawn and compared; the result carries the three images."""
    monkeypatch.delenv("PARITY_ALLOWED_HOSTS", raising=False)
    pid = par_ctx["plan"]["id"]
    put = lambda body: client.put(f"/api/migration/plans/{pid}/parity/settings", json=body, **{H: maintainer[H]})  # noqa: E731
    assert put({"old_url": "", "new_url": par_ctx["new"]}).status_code == 200
    assert client.post(f"/api/migration/plans/{pid}/parity/replays", json={"screenshots": True}, **{H: maintainer[H]}).status_code == 400   # needs the old URL
    assert put({"old_url": par_ctx["old"], "new_url": par_ctx["new"], "rules": {"visual_tolerance": 0}}).json()["screenshots"] in ("playwright", "browser")
    st = client.post(f"/api/migration/plans/{pid}/parity/replays", json={"screenshots": True}, **{H: maintainer[H]})
    assert st.status_code == 200, st.text
    d = _wait(client, st.json()["id"], maintainer[H], 120)
    assert d["status"] == "succeeded" and d["screenshots"] is True
    res = client.get(f"/api/migration/plans/{pid}/parity?replay_id={d['id']}", **{H: member[H]}).json()
    page = next(x for x in res if x["request"]["path"] == "/")
    js = next(x for x in res if x["request"]["path"] == "/Home/Index/7")
    assert "visual" not in js["checks"]                                       # JSON is not drawn
    assert page["checks"]["visual"] is False and page["visual"]["changed_pct"] > 0   # the dates differ on screen, though the body check ignores them
    full = client.get(f"/api/migration/parity/results/{page['id']}", **{H: member[H]}).json()
    assert set(full["screens"]) == {"old", "new", "diff"} and full["screens"]["diff"].startswith("data:image/jpeg;base64,")
    assert "screens" not in client.get(f"/api/migration/parity/results/{js['id']}", **{H: member[H]}).json()
