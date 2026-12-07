"""Migration assistant phase 4.1: request recorder (masking, entry-point matching, generated recorder, import API)."""
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from migration_assistant import net10, recorder

H = "headers"
FIXTURE = Path(__file__).parent / "fixtures" / "shop_net48"
PROJECTS = [{"path": "Shop.Core/Shop.Core.csproj", "kind": "Class library"},
            {"path": "Shop.Web/Shop.Web.csproj", "kind": "ASP.NET MVC 5 app"},
            {"path": "Shop.Service/Shop.Service.csproj", "kind": "Windows service"}]
M = recorder.MASK


# ------------------------------------------------------------------ masking

def test_masker_headers_fields_and_patterns():
    m = recorder.Masker(None)
    assert m.head({"Authorization": "Bearer x", "cookie": "a=b", "Referer": "https://x/?to=jane@contoso.com"}) == \
        {"Authorization": M, "cookie": M, "Referer": f"https://x/?to={M}"}
    assert m.query("?Email=jane%40x.com&page=2&ConfirmPassword=x&note=call 4111 1111 1111 1111") == f"?Email={M}&page=2&ConfirmPassword={M}&note=call {M}"
    assert m.body("UserName=jane&Password=hunter2&__RequestVerificationToken=abc", "application/x-www-form-urlencoded") == \
        f"UserName=jane&Password={M}&__RequestVerificationToken={M}"
    body = json.loads(m.body(json.dumps({"name": "Jane", "customer": {"email_address": "j@x.io", "cards": [{"cvv": "123"}]}, "notes": ["mail j@x.io"],
                                         "api_key": {"nested": 1}, "total": 3}), "application/json; charset=utf-8"))
    assert body == {"name": "Jane", "customer": {"email_address": M, "cards": [{"cvv": M}]}, "notes": [f"mail {M}"], "api_key": M, "total": 3}
    assert m.body('{"broken": "j@x.io"', "application/json") == '{"broken": "' + M + '"'   # not JSON: patterns only
    assert m.body("<p>SSN 123-45-6789</p>", "text/html") == f"<p>SSN {M}</p>"
    custom = recorder.Masker({"mask_headers": ["X-Tenant"], "mask_fields": ["account"], "mask_patterns": [r"ACC-\d+", "(bad"]})
    assert custom.head({"X-Tenant": "t1", "Authorization": "keep"}) == {"X-Tenant": M, "Authorization": "keep"}
    assert custom.query("account_no=7&ref=ACC-99&email=a@b.co") == f"account_no={M}&ref={M}&email=a@b.co"   # invalid regex ignored


def test_clean_rules_and_settings():
    assert recorder.clean_rules(None) == recorder.DEFAULT_RULES
    assert recorder.clean_rules({"mask_fields": [" pin ", ""]})["mask_fields"] == ["pin"]
    s = recorder.recorder_settings("old", {}, enabled=True)
    assert s["Enabled"] is True and s["Side"] == "old" and "Authorization" in s["MaskHeaders"]


# ------------------------------------------------------------------ entry-point matching

ENTRIES = [{"entry_id": "a", "label": "HomeController.About", "route": "/Home/About/{id?}", "verbs": ["ANY"]},
           {"entry_id": "c", "label": "HomeController.Contact", "route": "/Home/Contact/{id?}", "verbs": ["ANY"]},
           {"entry_id": "g", "label": "OrdersController.Get", "route": "/api/Orders/{id}", "verbs": ["GET"]},
           {"entry_id": "p", "label": "OrdersController.Post", "route": "/api/Orders", "verbs": ["POST"]},
           {"entry_id": "f", "label": "FilesController.Get", "route": "/files/{**path}", "verbs": ["GET"]}]


def test_matcher_route_values_templates_and_learned():
    match = recorder.build_matcher(ENTRIES)
    assert match({"method": "GET", "path": "/", "route": {"controller": "Home", "action": "Contact"}}, {}) == ("c", "route_values")
    assert match({"method": "GET", "path": "/home/about"}, {}) == ("a", "template")
    assert match({"method": "GET", "path": "/Home/About/7/"}, {}) == ("a", "template")
    assert match({"method": "GET", "path": "/api/orders/5"}, {}) == ("g", "template")
    assert match({"method": "POST", "path": "/api/orders"}, {}) == ("p", "template")
    assert match({"method": "DELETE", "path": "/api/orders/5"}, {}) == (None, None)          # no entry for that verb
    assert match({"method": "GET", "path": "/files/a/b/c.pdf"}, {}) == ("f", "template")
    assert match({"method": "GET", "path": "/"}, {}) == (None, None)
    assert match({"method": "GET", "path": "/"}, {("GET", "/"): "c"}) == ("c", "learned")


def test_parse_lines_skips_what_is_not_a_recording():
    good = json.dumps({"side": "old", "method": "GET", "path": "/"})
    recs, problems = recorder.parse_lines("\n".join([good, "not json", json.dumps({"side": "x", "method": "GET", "path": "/"}), "", json.dumps([1])]))
    assert len(recs) == 1 and len(problems) == 3


# ------------------------------------------------------------------ generated recorder

def _scaffolded(tmp_path: Path) -> Path:
    base = tmp_path / "shop"
    shutil.copytree(FIXTURE, base)
    net10.scaffold(base, PROJECTS)
    return base


def test_add_recorder_to_scaffolded_solution(tmp_path):
    assert recorder.add_recorder(tmp_path, PROJECTS, None)[0] == []   # nothing to add to without src.net10
    base = _scaffolded(tmp_path)
    changed, notes, targets = recorder.add_recorder(base, PROJECTS, {"mask_fields": ["password", "iban"]})
    out = base / net10.OUT_DIR
    assert targets == ["src.net10/Shop.Web/Shop.Web.csproj", "src.net10/DevAtlas.Recorder/DevAtlas.Recorder.csproj"]
    prog = (out / "Shop.Web/Program.cs").read_text(encoding="utf-8")
    assert prog.count("app.UseDevAtlasRecorder();") == 1 and "using DevAtlas.Migration;" in prog
    assert prog.index("var app = builder.Build();") < prog.index("app.UseDevAtlasRecorder();") < prog.index("UseExceptionHandler")
    web = json.loads((out / "Shop.Web/appsettings.json").read_text(encoding="utf-8"))
    assert web["DevAtlas"]["Recorder"]["Enabled"] is False and web["DevAtlas"]["Recorder"]["Side"] == "new"
    assert web["DevAtlas"]["Recorder"]["MaskFields"] == ["password", "iban"] and web["AppSettings"]["Currency"] == "EUR"
    assert (out / "Shop.Web/DevAtlas.Migration/ParityRecorder.cs").read_text(encoding="utf-8") == recorder.RECORDER_CS
    assert not (out / "Shop.Service/DevAtlas.Migration/ParityRecorder.cs").exists()   # a worker has no HTTP pipeline
    proxy = json.loads((out / "DevAtlas.Recorder/appsettings.json").read_text(encoding="utf-8"))
    assert proxy["DevAtlas"]["Recorder"]["Enabled"] is True and proxy["DevAtlas"]["Recorder"]["Side"] == "old"
    assert proxy["ReverseProxy"]["Clusters"]["old"]["Destinations"]["old"]["Address"] == "http://localhost:5000/"
    assert "Yarp.ReverseProxy" in (out / "DevAtlas.Recorder/DevAtlas.Recorder.csproj").read_text(encoding="utf-8")
    assert "parity-recordings/" in (out / ".gitignore").read_text(encoding="utf-8")
    assert any("placeholder" in n for n in notes)
    # running it again changes nothing
    assert recorder.add_recorder(base, PROJECTS, {"mask_fields": ["password", "iban"]})[0] == []


def test_old_app_url_from_iis_express_settings(tmp_path):
    (tmp_path / "W").mkdir()
    (tmp_path / "W/W.csproj").write_text("<Project><ProjectExtensions><IISUrl>https://localhost:44358</IISUrl></ProjectExtensions></Project>", encoding="utf-8")
    assert recorder.old_app_url(tmp_path, [{"path": "W/W.csproj"}]) == "https://localhost:44358/"


# ------------------------------------------------------------------ API: rules, import, summary

def _texts(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8-sig") for p in root.rglob("*")
            if p.is_file() and p.suffix.lower() in (".cs", ".csproj", ".config", ".sln", ".cshtml", ".asax")}


@pytest.fixture(scope="module")
def rec_ctx(client, maintainer, db):
    files = _texts(FIXTURE)
    r = client.post("/api/ingest", json={"files": [{"path": k, "content": v} for k, v in files.items()]}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = next(p["slug"] for p in r.json()["projects"] if p["name"] == "Shop.Web")
    plan = client.post("/api/migration/plans", json={"project": slug}, **{H: maintainer[H]}).json()
    assert client.post(f"/api/migration/plans/{plan['id']}/generate", json={}, **{H: maintainer[H]}).status_code == 200
    yield {"plan": plan}
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
    for coll in ("migration_plans", "migration_items", "transformation_runs", "parity_recordings"):
        db[coll].delete_many({})


def test_recorder_rules_api(client, maintainer, member, rec_ctx):
    pid = rec_ctx["plan"]["id"]
    got = client.get(f"/api/migration/plans/{pid}/recorder", **{H: member[H]}).json()
    assert got["rules"] == recorder.DEFAULT_RULES
    body = {"mask_headers": ["Authorization"], "mask_fields": ["password", "iban"], "mask_patterns": [r"\bIBAN\w+"]}
    assert client.put(f"/api/migration/plans/{pid}/recorder", json=body, **{H: member[H]}).status_code == 403
    assert client.put(f"/api/migration/plans/{pid}/recorder", json={**body, "mask_patterns": ["(bad"]}, **{H: maintainer[H]}).status_code == 400
    r = client.put(f"/api/migration/plans/{pid}/recorder", json=body, **{H: maintainer[H]})
    assert r.status_code == 200 and r.json()["rules"] == body
    assert client.get(f"/api/migration/plans/{pid}", **{H: member[H]}).json()["recorder"] == body
    client.put(f"/api/migration/plans/{pid}/recorder", json=recorder.DEFAULT_RULES, **{H: maintainer[H]})


def _line(side, method, path, rid, **kw):
    return json.dumps({"v": 1, "id": rid, "side": side, "at": "2026-12-06T10:00:00Z", "method": method, "path": path, "status": kw.pop("status", 200),
                       "duration_ms": 3.2, "request": {"headers": {"Cookie": "auth=secret"}, "content_type": kw.get("ct"), "body": kw.get("body")},
                       "response": {"headers": {}, "content_type": "text/html", "size": 10, "body": "<p>hi jane@contoso.com</p>"}, **kw.get("extra", {})})


def test_import_match_and_summary(client, maintainer, member, rec_ctx):
    pid = rec_ctx["plan"]["id"]
    items = client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json()
    home = next(i for i in items if i["kind"] == "entry_point" and i["title"].startswith("HomeController.Index"))
    new = "\n".join([_line("new", "GET", "/", "n1", extra={"route": {"controller": "Home", "action": "Index"}}),
                     _line("new", "POST", "/Home/Index", "n2", ct="application/x-www-form-urlencoded", body="q=1&Password=hunter2",
                           extra={"route": {"controller": "Home", "action": "Index"}})])
    old = "\n".join([_line("old", "GET", "/", "o1"), _line("old", "GET", "/home/index/3", "o2"), _line("old", "GET", "/nowhere", "o3", status=404), "junk"])
    assert client.post(f"/api/migration/plans/{pid}/recordings", json={"content": old}, **{H: member[H]}).status_code == 403
    assert client.post(f"/api/migration/plans/{pid}/recordings", json={"content": "nope\n"}, **{H: maintainer[H]}).status_code == 400

    r = client.post(f"/api/migration/plans/{pid}/recordings", json={"content": old, "file_name": "recordings-old.jsonl"}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["imported"] == 3 and d["skipped"] == 1 and d["sides"] == {"old": 3, "new": 0}
    assert d["summary"]["unmatched"]["old"] == 2   # "/" is not known yet, /nowhere never is
    d = client.post(f"/api/migration/plans/{pid}/recordings", json={"content": new}, **{H: maintainer[H]}).json()
    assert d["imported"] == 2 and d["rematched"] == 1   # the new app taught DevAtlas that "/" is HomeController.Index
    again = client.post(f"/api/migration/plans/{pid}/recordings", json={"content": new}, **{H: maintainer[H]}).json()
    assert again["imported"] == 0 and again["duplicates"] == 2

    s = client.get(f"/api/migration/plans/{pid}/recordings/summary", **{H: member[H]}).json()
    row = next(e for e in s["entries"] if e["entry_id"] == home["entry_id"])
    assert (row["old"], row["new"]) == (2, 2) and row["statuses"]["old"] == {"200": 2}
    assert s["total"] == 5 and s["unmatched"] == {"old": 1, "new": 0} and s["covered_both"] >= 1
    assert client.get(f"/api/migration/plans/{pid}", **{H: member[H]}).json()["counts"]["recordings"] == 5

    lst = client.get(f"/api/migration/plans/{pid}/recordings?entry_id={home['entry_id']}&side=new", **{H: member[H]}).json()
    assert len(lst) == 2 and all("request" not in x for x in lst) and {x["matched_by"] for x in lst} == {"route_values"}
    post = next(x for x in lst if x["method"] == "POST")
    full = client.get(f"/api/migration/recordings/{post['id']}", **{H: member[H]}).json()
    assert full["request"]["body"] == f"q=1&Password={M}" and full["request"]["headers"]["Cookie"] == M
    assert full["response"]["body"] == f"<p>hi {M}</p>"     # masked again on import, whatever the recorder did
    unmatched = client.get(f"/api/migration/plans/{pid}/recordings?unmatched=true", **{H: member[H]}).json()
    assert [x["path"] for x in unmatched] == ["/nowhere"]

    assert client.delete(f"/api/migration/plans/{pid}/recordings", **{H: member[H]}).status_code == 403
    assert client.delete(f"/api/migration/plans/{pid}/recordings", **{H: maintainer[H]}).json() == {"removed": 5}


# ------------------------------------------------------------------ the generated middleware on .NET 10 (skipped without the SDK)

def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_recorder_middleware_on_dotnet(tmp_path, monkeypatch):
    import roslyn
    monkeypatch.delenv("ROSLYN_DISABLED", raising=False)
    roslyn.analyzer_command.cache_clear()
    cmd = roslyn.analyzer_command()
    roslyn.analyzer_command.cache_clear()
    if not cmd or not shutil.which("dotnet"):
        pytest.skip("Roslyn analyzer or dotnet SDK not available")
    base = _scaffolded(tmp_path)
    conv = subprocess.run([*cmd, "convert", str(base / net10.OUT_DIR), "--rules", "mvc,webapi,config,httpcontext", "--api-route", "api/{controller}/{id}",
                           "-o", str(tmp_path / "c.json")], capture_output=True, text=True, timeout=300)
    assert conv.returncode == 0, conv.stderr
    recorder.add_recorder(base, PROJECTS, None)
    web = base / net10.OUT_DIR / "Shop.Web"
    b = subprocess.run(["dotnet", "build", str(web / "Shop.Web.csproj"), "-nologo", "-v", "q", "-clp:NoSummary;ErrorsOnly"], capture_output=True, text=True, timeout=600)
    if b.returncode != 0 and ("NU1101" in b.stdout or "NU1301" in b.stdout):
        pytest.skip("NuGet is not reachable")
    assert b.returncode == 0, b.stdout[-3000:]
    port = _free_port()
    env = {**os.environ, "DevAtlas__Recorder__Enabled": "true", "ASPNETCORE_ENVIRONMENT": "Development"}
    proc = subprocess.Popen(["dotnet", "run", "--no-build", "--urls", f"http://127.0.0.1:{port}"], cwd=web, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(120):
            try:
                httpx.get(url + "/Content/Site.css", timeout=2)
                break
            except httpx.HTTPError:
                time.sleep(0.5)
        httpx.get(url + "/?email=jane%40contoso.com", headers={"Authorization": "Bearer abc"}, timeout=30)
        httpx.post(url + "/api/orders", json={"Customer": "Jane", "Email": "jane@contoso.com", "Password": "x"}, timeout=30)
        files = []
        for _ in range(20):
            files = list((web / "parity-recordings").glob("recordings-new-*.jsonl"))
            if files and len(files[0].read_text(encoding="utf-8").splitlines()) >= 2:
                break
            time.sleep(0.5)
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True) if os.name == "nt" else proc.kill()
    lines = [json.loads(x) for x in files[0].read_text(encoding="utf-8").splitlines()]
    assert all(not x["path"].endswith(".css") for x in lines)   # static files are skipped
    home = next(x for x in lines if x["path"] == "/")
    assert home["side"] == "new" and home["status"] == 200 and home["route"]["controller"] == "Home"
    assert home["query"] == f"?email={M}" and home["request"]["headers"]["Authorization"] == M and "<html" in home["response"]["body"].lower()
    post = next(x for x in lines if x["method"] == "POST")
    assert json.loads(post["request"]["body"]) == {"Customer": "Jane", "Email": M, "Password": M}
    assert "jane@contoso.com" not in files[0].read_text(encoding="utf-8")


def test_runner_recorder_step(tmp_path, monkeypatch):
    from migration_assistant import runner
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    state = {"recorder_rules": {"mask_fields": ["password"]}}
    res = runner.apply_steps("t-rec", base, "", PROJECTS, ["scaffold", "recorder"], [], None, state)
    assert [r["step"] for r in res] == ["scaffold", "recorder"]
    assert "src.net10/DevAtlas.Recorder/Program.cs" in res[1]["changed"]
    assert state["net10_targets"][-1] == "src.net10/DevAtlas.Recorder/DevAtlas.Recorder.csproj"
    assert "src.net10/Shop.Web/Shop.Web.csproj" in state["net10_targets"]
    assert state["recorder"]["web_projects"] == ["src.net10/Shop.Web/Shop.Web.csproj"]
    settings = json.loads((base / "src.net10/Shop.Web/appsettings.json").read_text(encoding="utf-8"))
    assert settings["DevAtlas"]["Recorder"]["MaskFields"] == ["password"]


# ------------------------------------------------------------------ 4.2 SQL capture

def test_sql_objects_and_surface():
    q = "SELECT o.Id FROM [dbo].[Orders] o JOIN Shop.dbo.Customers c ON c.Id = o.CustomerId WHERE c.Email = 'a@b.co'; INSERT INTO #t SELECT 1 FROM sys.objects; EXEC dbo.usp_Log @m = 1"
    assert recorder.sql_objects(q) == ["customers", "orders", "usp_log"]
    assert recorder.sql_objects("exec sp_executesql N'UPDATE [sales].[Invoice] SET Total = @p0', N'@p0 int', @p0 = 1") == ["sales.invoice"]
    assert recorder.sql_objects("dbo.usp_GetOrder", "StoredProcedure") == ["usp_getorder"]
    assert recorder.sql_objects("-- FROM Ghost\nSELECT 'FROM Fake' FROM Real") == ["real"]
    assert recorder.expected_objects(["read dbo.Orders", "exec usp_GetOrder", "write #tmp"]) == ["orders", "usp_getorder"]
    m = recorder.Masker(None)
    assert m.sql("SELECT * FROM Users WHERE Email = N'jane@x.com' AND Id = 3") == "SELECT * FROM Users WHERE Email = '?' AND Id = 3"


def test_sql_events_are_linked_by_time():
    recs = [{"at": "2026-12-07T10:00:00.0000000+00:00", "duration_ms": 100}, {"at": "2026-12-07T10:00:00.050Z", "duration_ms": 20},
            {"at": "2026-12-07T10:00:05Z", "duration_ms": 10}]
    t = recorder.parse_time
    events = [{"t": t("2026-12-07T10:00:00.030Z")}, {"t": t("2026-12-07T10:00:00.060Z")}, {"t": t("2026-12-07T10:00:05.100Z")},
              {"t": t("2026-12-07T10:01:00Z")}, {"t": None}]
    assert recorder.assign_sql(recs, events) == {0: 0, 1: 1, 2: 2}
    ev = recorder.clean_sql_event({"kind": "sql", "side": "old", "at": "2026-12-07T10:00:00.030Z", "text": "EXEC usp_Find @name = 'jane'",
                                   "type": "StoredProcedure", "object": "usp_Find", "duration_us": 1500}, recorder.Masker(None))
    assert ev["text"] == "EXEC usp_Find @name = '?'" and ev["objects"] == ["usp_find"] and ev["type"] == "StoredProcedure"
    lines, sql = [json.dumps({"kind": "sql", "side": "old", "text": "SELECT 1", "at": "x"}), json.dumps({"side": "old", "method": "GET", "path": "/"})], []
    recs2, problems = recorder.parse_lines("\n".join(lines), sql)
    assert len(recs2) == 1 and len(sql) == 1 and not problems


def test_sql_import_and_summary(client, maintainer, member, rec_ctx, db):
    from bson import ObjectId
    pid = rec_ctx["plan"]["id"]
    items = client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json()
    home = next(i for i in items if i["kind"] == "entry_point" and i["title"].startswith("HomeController.Index"))
    db.migration_items.update_one({"_id": ObjectId(home["id"])}, {"$set": {"detail.touches": ["read dbo.Orders", "read dbo.Customers"]}})
    new = json.dumps({"id": "s-n1", "side": "new", "at": "2026-12-07T10:00:00Z", "method": "GET", "path": "/", "status": 200, "duration_ms": 30,
                      "route": {"controller": "Home", "action": "Index"},
                      "sql": [{"text": "SELECT * FROM dbo.Orders WHERE Email = 'jane@x.com'", "type": "Text", "params": ["@id"], "ms": 1.2}]})
    old = json.dumps({"id": "s-o1", "side": "old", "at": "2026-12-07T10:00:00.0000000+00:00", "method": "GET", "path": "/", "status": 200, "duration_ms": 40})
    xe = "\n".join(json.dumps({"v": 1, "kind": "sql", "side": "old", "at": at, "text": text, "type": "Text", "duration_us": 900})
                   for at, text in [("2026-12-07T10:00:00.010Z", "SELECT * FROM Orders"), ("2026-12-07T10:00:00.020Z", "SELECT * FROM AuditLog"),
                                    ("2026-12-07T11:00:00Z", "SELECT * FROM Lonely")])
    d = client.post(f"/api/migration/plans/{pid}/recordings", json={"content": xe}, **{H: maintainer[H]}).json()
    assert d["sql_events"] == 3 and d["sql_linked"] == 0 and d["imported"] == 0      # no old recordings yet
    d = client.post(f"/api/migration/plans/{pid}/recordings", json={"content": new + "\n" + old}, **{H: maintainer[H]}).json()
    assert d["imported"] == 2 and d["sql_linked"] == 2
    again = client.post(f"/api/migration/plans/{pid}/recordings", json={"content": xe}, **{H: maintainer[H]}).json()
    assert again["sql_events"] == 0 and again["duplicates"] == 3
    s = client.get(f"/api/migration/plans/{pid}/recordings/summary", **{H: member[H]}).json()
    row = next(e for e in s["entries"] if e["entry_id"] == home["entry_id"])
    assert row["sql"] == {"expected": ["customers", "orders"], "old": ["auditlog", "orders"], "new": ["orders"], "only_old": ["auditlog"], "only_new": [],
                          "unexpected": ["auditlog"], "not_seen": ["customers"]}
    assert s["sql_events"] == 3 and s["sql_unlinked"] == 1
    newrec = client.get(f"/api/migration/plans/{pid}/recordings?entry_id={home['entry_id']}&side=new", **{H: member[H]}).json()[0]
    full = client.get(f"/api/migration/recordings/{newrec['id']}", **{H: member[H]}).json()
    assert full["sql"][0]["text"] == "SELECT * FROM dbo.Orders WHERE Email = '?'" and full["sql"][0]["objects"] == ["orders"]
    client.delete(f"/api/migration/plans/{pid}/recordings", **{H: maintainer[H]})
    assert db.parity_sql.count_documents({}) == 0


def _localdb() -> str | None:
    if os.name != "nt" or not shutil.which("sqllocaldb") or os.environ.get("DEVATLAS_SKIP_DOTNET"):
        return None
    p = subprocess.run(["sqllocaldb", "start", "MSSQLLocalDB"], capture_output=True, text=True)
    return r"Server=(localdb)\MSSQLLocalDB;Database=master;Integrated Security=true;TrustServerCertificate=true" if p.returncode == 0 else None


SQL_APP = """using DevAtlas.Migration;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Http;
using Microsoft.Data.SqlClient;

var builder = WebApplication.CreateBuilder(args);
var app = builder.Build();
app.UseDevAtlasRecorder();
app.MapGet("/q", async () => {
    await using var c = new SqlConnection(app.Configuration["Db"]);
    await c.OpenAsync();
    await using var cmd = new SqlCommand("SELECT COUNT(*) FROM sys.databases WHERE name = 'jane@contoso.com' OR name = @n", c);
    cmd.Parameters.AddWithValue("@n", "secret-value");
    return Results.Ok(await cmd.ExecuteScalarAsync());
});
app.Run();
"""


def test_new_app_sql_capture_on_localdb(tmp_path):
    conn = _localdb()
    if not conn or not shutil.which("dotnet"):
        pytest.skip("SQL Server LocalDB or dotnet not available")
    app = tmp_path / "SqlApp"
    (app / "DevAtlas.Migration").mkdir(parents=True)
    (app / "SqlApp.csproj").write_text(f"""<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>{net10.TFM}</TargetFramework></PropertyGroup>
<ItemGroup><PackageReference Include="Microsoft.Data.SqlClient" Version="{recorder.SQLCLIENT_VERSION}" /></ItemGroup></Project>""", encoding="utf-8")
    (app / "Program.cs").write_text(SQL_APP, encoding="utf-8")
    (app / "DevAtlas.Migration/ParityRecorder.cs").write_text(recorder.RECORDER_CS, encoding="utf-8")
    (app / "appsettings.json").write_text(json.dumps({"Db": conn, "DevAtlas": {"Recorder": recorder.recorder_settings("new", None, True)}}), encoding="utf-8")
    b = subprocess.run(["dotnet", "build", str(app / "SqlApp.csproj"), "-nologo", "-v", "q", "-clp:NoSummary;ErrorsOnly"], capture_output=True, text=True, timeout=600)
    if b.returncode != 0 and ("NU1101" in b.stdout or "NU1301" in b.stdout):
        pytest.skip("NuGet is not reachable")
    assert b.returncode == 0, b.stdout[-3000:]
    port = _free_port()
    proc = subprocess.Popen(["dotnet", "run", "--no-build", "--urls", f"http://127.0.0.1:{port}"], cwd=app, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/q", timeout=30)
                break
            except httpx.HTTPError:
                time.sleep(0.5)
        assert r.status_code == 200, r.text
        time.sleep(1)
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    text = next((app / "parity-recordings").glob("recordings-new-*.jsonl")).read_text(encoding="utf-8")
    line = json.loads(text.splitlines()[-1])
    sql = line["sql"]
    assert len(sql) == 1 and sql[0]["text"] == "SELECT COUNT(*) FROM sys.databases WHERE name = '?' OR name = @n"
    assert sql[0]["params"] == ["@n"] and sql[0]["ms"] is not None and "secret-value" not in text and "jane@" not in text
