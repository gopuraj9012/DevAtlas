"""Migration assistant phase 4.4: characterization tests generated from old-app recordings."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from migration_assistant import characterize, net10

FIXTURE = Path(__file__).parent / "fixtures" / "shop_net48"
PROJECTS = [{"path": "Shop.Core/Shop.Core.csproj", "kind": "Class library"},
            {"path": "Shop.Web/Shop.Web.csproj", "kind": "ASP.NET MVC 5 app"},
            {"path": "Shop.Service/Shop.Service.csproj", "kind": "Windows service"}]


def _rec(rid, method, path, body, ct="text/html; charset=utf-8", entry="e1", status=200, side="old", **resp):
    return {"rid": rid, "side": side, "method": method, "path": path, "query": None, "status": status, "entry_id": entry,
            "request": {"headers": {"Accept": "*/*", "Cookie": "***"}},
            "response": {"headers": {"Content-Type": ct, **resp.pop("headers", {})}, "content_type": ct, "body": body, **resp}}


def test_cases_from_recordings():
    recs = [_rec("1", "GET", "/", "<p>a</p>"), _rec("2", "GET", "/", "<p>again</p>"),           # same request: one case
            _rec("3", "POST", "/", "x"), _rec("4", "GET", "/new", "x", side="new"),            # unsafe and new-side: left out
            _rec("5", "GET", "/img", None, ct="image/png"), _rec("6", "GET", "/big", "x" * 10, truncated=True),
            _rec("7", "GET", "/go", "", status=302, headers={"Location": "http://old:8080/Home"}), _rec("8", "GET", "/x", "x", entry=None)]
    got = characterize.cases(recs, {"e1": "HomeController.Index"})
    cs = got["e1"]
    assert [c["path"] for c in cs] == ["/", "/img", "/big", "/go"]
    assert cs[0]["name"] == "HomeController.Index: GET /" and cs[0]["contentType"] == "text/html" and cs[0]["expected"] == "<p>a</p>"
    assert cs[0]["headers"] == {"Accept": "*/*"}
    assert not cs[1]["compareBody"] and not cs[2]["compareBody"] and cs[3]["location"] == "/Home" and cs[3]["status"] == 302
    assert len(characterize.cases([_rec(str(i), "GET", f"/p{i}", "x") for i in range(40)], {})["e1"]) == characterize.PER_ENTRY


def test_add_characterization_to_scaffolded_solution(tmp_path):
    assert characterize.add_characterization(tmp_path, [], [], None, None)[0] == []
    base = tmp_path / "shop"
    shutil.copytree(FIXTURE, base)
    net10.scaffold(base, PROJECTS)
    entries = [{"entry_id": "e1", "label": "HomeController.Index", "project": "Shop.Web"}, {"entry_id": "e2", "label": "Api/Orders", "project": "Shop.Web"}]
    recs = [_rec("1", "GET", "/", "<p>a</p>"), _rec("2", "GET", "/api/orders", '{"id": 1}', ct="application/json", entry="e2")]
    changed, notes, targets = characterize.add_characterization(base, recs, entries, {"body_patterns": [r"\d{17}"]}, {"mask_fields": ["iban"]})
    tdir = base / net10.OUT_DIR / "Shop.Web.Characterization"
    assert targets == ["src.net10/Shop.Web.Characterization/Shop.Web.Characterization.csproj"]
    proj = (tdir / "Shop.Web.Characterization.csproj").read_text(encoding="utf-8")
    assert r'<ProjectReference Include="..\Shop.Web\Shop.Web.csproj" />' in proj and "Microsoft.AspNetCore.Mvc.Testing" in proj
    assert sorted(p.name for p in (tdir / "Snapshots").iterdir()) == ["Api_Orders.json", "HomeController.Index.json"]
    rules = json.loads((tdir / "characterization-rules.json").read_text(encoding="utf-8"))
    assert rules["bodyPatterns"] == [r"\d{17}"] and rules["maskFields"] == ["iban"]
    assert "WebApplicationFactory<Program>" in (tdir / "CharacterizationTests.cs").read_text(encoding="utf-8")
    assert "2 characterization test(s) for 2 entry point(s)" in notes[0]
    assert characterize.add_characterization(base, recs, entries, {"body_patterns": [r"\d{17}"]}, {"mask_fields": ["iban"]})[0] == []   # idempotent
    changed, _, _ = characterize.add_characterization(base, recs[:1], entries, {"body_patterns": [r"\d{17}"]}, {"mask_fields": ["iban"]})
    assert changed == ["src.net10/Shop.Web.Characterization/Snapshots/Api_Orders.json"] and not (tdir / "Snapshots/Api_Orders.json").exists()


def test_runner_characterize_step(tmp_path):
    from migration_assistant import runner
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    state = {"characterize": {"recordings": [_rec("1", "GET", "/", "<p>a</p>")], "entries": [{"entry_id": "e1", "label": "Home", "project": "Shop.Web"}], "count": 1}}
    res = runner.apply_steps("t-char", base, "", PROJECTS, ["scaffold", "recorder", "characterize"], [], None, state)
    assert [r["step"] for r in res] == ["scaffold", "recorder", "characterize"]
    assert state["net10_targets"][-1] == "src.net10/Shop.Web.Characterization/Shop.Web.Characterization.csproj"
    assert state["characterization"]["cases"] == 1


MINI_PROGRAM = '''var builder = WebApplication.CreateBuilder(args);
var app = builder.Build();
app.MapGet("/", () => Results.Content("<!DOCTYPE html><html><body><p id='b' class='a'>Hello   world</p><a href='/Content/Site.css?v=abcdef12'>x</a><footer>© 2027</footer></body></html>", "text/html"));
app.MapGet("/api/item/{id}", (int id) => Results.Json(new { id, email = "jane@contoso.com", traceId = Guid.NewGuid() }));
app.MapGet("/go", () => Results.Redirect("/"));
app.Run();
'''


def test_generated_tests_run_on_dotnet(tmp_path):
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK not installed")
    sdks = subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True).stdout
    if not re.search(r"^10\.", sdks, re.M):
        pytest.skip(".NET 10 SDK not installed")
    web = tmp_path / net10.OUT_DIR / "Mini"
    web.mkdir(parents=True)
    (web / "Mini.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net10.0</TargetFramework>'
                                     '<ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>', encoding="utf-8")
    (web / "Program.cs").write_text(MINI_PROGRAM, encoding="utf-8")
    html = '<!DOCTYPE html>\n<html><body>\n  <p class="a" id="b">Hello world</p>\n  <a href="/content/site.css?v=zzzzzz99">x</a>\n  <footer>© 2025</footer>\n</body></html>'
    recs = [_rec("1", "GET", "/", html),
            _rec("2", "GET", "/api/item/7", '{"traceId":"t","email":"***","id":7}', ct="application/json; charset=utf-8"),
            _rec("3", "GET", "/api/item/8", '{"traceId":"t","email":"***","id":9}', ct="application/json; charset=utf-8"),   # the new app differs
            _rec("4", "GET", "/go", "", status=302, ct=None, headers={"Location": "http://old.example/"})]
    recs[3]["response"]["headers"] = {"Location": "http://old.example/"}
    _, _, targets = characterize.add_characterization(tmp_path, recs, [{"entry_id": "e1", "label": "Mini", "project": "Mini"}], None, None)
    assert targets
    try:
        out = subprocess.run([dotnet, "test", str(tmp_path / targets[0])], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        pytest.skip("dotnet test timed out (package restore?)")
    text = out.stdout + out.stderr
    if "error NU1" in text:
        pytest.skip("NuGet restore failed (offline?)")
    assert re.search(r"Failed:\s+1, Passed:\s+3", text), text[-3000:]
    assert "Mini: GET /api/item/8" in text
