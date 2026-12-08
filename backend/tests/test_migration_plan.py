"""Migration assistant phase 1 (1.4-1.7): strategies, waves, work items, CSV and GitHub export, plan PDF."""
import asyncio

import httpx
import pytest

import migration_assistant.api as ma_api
from migration_assistant import planner
from migration_assistant.export import create_github_issues, issue_body, to_csv
from migration_assistant.strategy import recommend

H = "headers"
OLD = '<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003"><PropertyGroup><TargetFrameworkVersion>v4.8</TargetFrameworkVersion>'

FILES = [
    {"path": "Shop.sln", "content": 'Project("{FAE}") = "Core", "Core\\Core.csproj", "{1}"\nEndProject\nProject("{FAE}") = "Web", "Web\\Web.csproj", "{2}"\nEndProject\n'},
    {"path": "Core/Core.csproj", "content": OLD + "<AssemblyName>Shop.Core</AssemblyName></PropertyGroup></Project>"},
    {"path": "Core/OrderRepository.cs", "content": """namespace Shop.Core {
  public class OrderRepository {
    public void Save(int id) { var sql = "INSERT INTO Orders (Id) VALUES (@id)"; }
  }
}"""},
    {"path": "Web/Web.csproj", "content": OLD + "</PropertyGroup><ItemGroup><ProjectReference Include=\"..\\Core\\Core.csproj\" /></ItemGroup></Project>"},
    {"path": "Web/packages.config", "content": '<packages><package id="Microsoft.AspNet.Mvc" version="5.2.9" /></packages>'},
    {"path": "Web/Controllers/OrdersController.cs", "content": """using System.Web.Mvc;
using Shop.Core;
namespace Shop.Web.Controllers {
  [Authorize]
  public class OrdersController : Controller {
    private readonly OrderRepository _repo = new OrderRepository();
    public ActionResult Index() { return View(); }
    [HttpPost] [ValidateAntiForgeryToken]
    public ActionResult Create(int id) { _repo.Save(id); return RedirectToAction("Index"); }
  }
}"""},
    {"path": "Web/Views/Orders/Index.cshtml", "content": "@using (Html.BeginForm(\"Create\", \"Orders\")) { }"},
    {"path": "Legacy/default.asp", "content": "<% Response.Write \"hi\" %>"},
    {"path": "Api/Api.csproj", "content": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>'},
    {"path": "Api/Program.cs", "content": "var app = WebApplication.Create(); app.MapGet(\"/ping\", () => \"pong\"); app.Run();"},
]


@pytest.fixture(scope="module")
def plan_ctx(client, maintainer, db):
    r = client.post("/api/ingest", json={"files": FILES}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = next(p["slug"] for p in r.json()["projects"] if p["name"] == "Web")
    plan = client.post("/api/migration/plans", json={"project": slug}, **{H: maintainer[H]}).json()
    yield {"codebase": cb, "plan": plan, "slug": slug}
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
    for coll in ("migration_plans", "migration_items"):
        db[coll].delete_many({})


def test_strategy_rules():
    asp = recommend({"kind": "Classic ASP site", "framework_family": "framework", "findings": [], "score": 20, "lines": 500})
    assert asp["strategy"] == "rebuild" and asp["recipe"] == "classic_asp"
    big = recommend({"kind": "ASP.NET MVC 5 app", "framework_family": "framework", "findings": [], "score": 60, "lines": 80000})
    small = recommend({"kind": "ASP.NET MVC 5 app", "framework_family": "framework", "findings": [], "score": 80, "lines": 3000})
    assert big["strategy"] == "strangler" and small["strategy"] == "in_place"
    old = recommend({"kind": "Class library", "framework_family": "framework", "findings": [{"id": "clr2"}, {"id": "project-format"}], "score": 70, "lines": 100})
    assert old["strategy"] == "in_place" and len(old["prerequisites"]) == 2 and "4.8" in old["prerequisites"][0]
    remoting = recommend({"kind": "Class library", "framework_family": "framework", "findings": [{"id": "remoting"}], "score": 40, "lines": 100})
    assert remoting["strategy"] == "rebuild"
    assert recommend({"kind": "Class library", "framework_family": "modern", "findings": []})["strategy"] == "done"


def test_waves_cap_and_cycles():
    def proj(name, days):
        return {"name": name, "path": f"{name}/{name}.csproj", "kind": "Class library", "framework": "net48", "framework_family": "framework", "sdk_style": True,
                "score": 90, "lines": 100, "findings": [], "categories": [], "effort": {"days": days}}
    projects = [proj("A", 15), proj("B", 10), proj("C", 3), proj("D", 3)]
    deps = {"nodes": [{"id": "A/A.csproj", "layer": 0, "depends_on": [], "dependents_total": 2}, {"id": "B/B.csproj", "layer": 1, "depends_on": ["A/A.csproj"], "dependents_total": 0},
                      {"id": "C/C.csproj", "layer": 1, "depends_on": ["D/D.csproj"], "in_cycle": True}, {"id": "D/D.csproj", "layer": 1, "depends_on": ["C/C.csproj"], "in_cycle": True}],
            "summary": {"cycles": [{"projects": ["C/C.csproj", "D/D.csproj"]}]}}
    res = planner.build({"projects": projects}, deps, [])
    w = {s["project"]: s["wave"] for s in res["strategies"].values()}
    assert w["A"] == 1 and w["B"] >= w["A"] and w["C"] == w["D"]           # leaf first, cycle together
    assert all(x["days"] <= planner.WAVE_CAP_DAYS or len(x["projects"]) == 1 for x in res["waves"] if x["wave"] > 0)
    assert res["waves"][0]["wave"] != 0                                     # all SDK-style, no prerequisites: no prep wave


def test_generate_plan(client, maintainer, member, plan_ctx, db):
    pid = plan_ctx["plan"]["id"]
    assert client.post(f"/api/migration/plans/{pid}/generate", json={}, **{H: member[H]}).status_code == 403
    r = client.post(f"/api/migration/plans/{pid}/generate", json={}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    plan = r.json()
    s = {x["project"]: x for x in plan["strategies"]}
    assert s["Web"]["strategy"] == "in_place" and s["Web"]["recipe"] == "mvc" and s["Shop.Core"]["recipe"] == "library"
    assert s["Legacy"]["strategy"] == "rebuild" and s["Api"]["strategy"] == "done"
    assert s["Shop.Core"]["wave"] <= s["Web"]["wave"]
    assert plan["waves"][0]["wave"] == 0 and "Prepare" in plan["waves"][0]["name"]                # old-style projects get a prep wave
    items = client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json()
    kinds = {i["kind"] for i in items}
    assert {"project_prep", "project_convert", "entry_point"} <= kinds
    create = next(i for i in items if i["kind"] == "entry_point" and i["title"].startswith("OrdersController.Create"))
    assert create["detail"]["route"] and create["detail"]["auth"] == "authenticated" and create["wave"] == s["Web"]["wave"]
    assert isinstance(create["detail"]["touches"], list)
    assert not any(i["project"] == "Api/Api.csproj" for i in items)                     # modern projects get no items
    assert plan["plan_summary"]["items"] == len(items) and plan["created"] == len(items)

    # regenerate: refused without replace; with replace, started items are kept and not duplicated
    assert client.post(f"/api/migration/plans/{pid}/generate", json={}, **{H: maintainer[H]}).status_code == 409
    client.patch(f"/api/migration/items/{create['id']}", json={"status": "in_progress"}, **{H: maintainer[H]})
    again = client.post(f"/api/migration/plans/{pid}/generate", json={"replace": True}, **{H: maintainer[H]}).json()
    assert again["kept"] == 1 and again["created"] == len(items) - 1
    titles = [i["title"] for i in client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json()]
    assert titles.count(create["title"]) == 1

    # override a strategy; it survives regeneration
    over = client.put(f"/api/migration/plans/{pid}/strategies", json={"path": "Web/Web.csproj", "strategy": "strangler", "note": "keep releases small"}, **{H: maintainer[H]})
    assert next(x for x in over.json()["strategies"] if x["project"] == "Web")["override"] == "strangler"
    regen = client.post(f"/api/migration/plans/{pid}/generate", json={"replace": True}, **{H: maintainer[H]}).json()
    assert next(x for x in regen["strategies"] if x["project"] == "Web")["override"] == "strangler"
    assert db.audit.find_one({"action": "migration.strategy_override"})

    csv = client.get(f"/api/migration/plans/{pid}/export.csv", **{H: member[H]})
    assert csv.status_code == 200 and csv.text.splitlines()[0].startswith("wave,kind,title") and "OrdersController.Create" in csv.text
    pdf = client.get(f"/api/migration/plans/{pid}/plan.pdf", **{H: member[H]})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_github_export(client, maintainer, plan_ctx, monkeypatch, db):
    pid = plan_ctx["plan"]["id"]
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert client.post(f"/api/migration/plans/{pid}/export/github", json={"repo": "acme/shop"}, **{H: maintainer[H]}).status_code == 503
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    assert client.post(f"/api/migration/plans/{pid}/export/github", json={"repo": "not a repo"}, **{H: maintainer[H]}).status_code == 400
    sent = []

    def handler(req):
        sent.append(req)
        if len(sent) == 3:
            return httpx.Response(403, json={"message": "nope"})
        return httpx.Response(201, json={"html_url": f"https://github.com/acme/shop/issues/{len(sent)}"})

    real = ma_api.create_github_issues

    async def fake(repo, plan, items, labels, client=None):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await real(repo, plan, items, labels, client=c)

    monkeypatch.setattr(ma_api, "create_github_issues", fake)
    r = client.post(f"/api/migration/plans/{pid}/export/github", json={"repo": "acme/shop", "waves": [0, 1, 2, 3, 4]}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["created"] == 2 and j["error"] and "token" in j["error"]
    assert sent[0].headers["authorization"] == "Bearer test-token" and b"Created by DevAtlas" in sent[0].content
    assert db.migration_items.count_documents({"issue_url": {"$ne": None}}) == 2
    sent.clear()
    r2 = client.post(f"/api/migration/plans/{pid}/export/github", json={"repo": "acme/shop", "limit": 1}, **{H: maintainer[H]}).json()
    assert r2["created"] == 1 and db.migration_items.count_documents({"issue_url": {"$ne": None}}) == 3     # already-exported items are skipped


def test_jira_and_boards_export(client, maintainer, member, plan_ctx, monkeypatch, db):
    """6.5: the same export, to Jira and Azure Boards; items already exported anywhere are skipped."""
    pid = plan_ctx["plan"]["id"]
    for k in ("JIRA_URL", "JIRA_EMAIL", "JIRA_API_TOKEN", "JIRA_TOKEN", "AZURE_DEVOPS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert client.post(f"/api/migration/plans/{pid}/export/jira", json={"project_key": "SHOP"}, **{H: member[H]}).status_code == 403
    assert client.post(f"/api/migration/plans/{pid}/export/jira", json={"project_key": "SHOP"}, **{H: maintainer[H]}).status_code == 503
    assert client.get("/api/migration/integrations", **{H: member[H]}).json()["jira"] is False
    monkeypatch.setenv("JIRA_URL", "https://contoso.atlassian.net")
    monkeypatch.setenv("JIRA_TOKEN", "pat")
    assert client.get("/api/migration/integrations", **{H: member[H]}).json()["jira"] is True
    before = db.migration_items.count_documents({"issue_url": {"$ne": None}})
    real_jira, real_boards = ma_api.integrations.create_jira_issues, ma_api.integrations.create_boards_items

    async def jira(key, itype, plan, items, labels, client=None):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(201, json={"key": "SHOP-7"}))) as c:
            return await real_jira(key, itype, plan, items, labels, client=c)

    async def boards(org, project, wit, plan, items, tags, area, iteration, client=None):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"id": 3, "_links": {"html": {"href": "https://dev.azure.com/c/p/_workitems/edit/3"}}}))) as c:
            return await real_boards(org, project, wit, plan, items, tags, area, iteration, client=c)

    monkeypatch.setattr(ma_api.integrations, "create_jira_issues", jira)
    monkeypatch.setattr(ma_api.integrations, "create_boards_items", boards)
    r = client.post(f"/api/migration/plans/{pid}/export/jira", json={"project_key": "SHOP", "limit": 1}, **{H: maintainer[H]})
    assert r.status_code == 200 and r.json()["issues"] == ["https://contoso.atlassian.net/browse/SHOP-7"]
    assert client.post(f"/api/migration/plans/{pid}/export/azure-boards", json={"organization": "c", "project": "p", "limit": 1}, **{H: maintainer[H]}).status_code == 503
    monkeypatch.setenv("AZURE_DEVOPS_TOKEN", "pat")
    r = client.post(f"/api/migration/plans/{pid}/export/azure-boards", json={"organization": "c", "project": "p", "limit": 1}, **{H: maintainer[H]})
    assert r.status_code == 200 and r.json()["created"] == 1
    assert db.migration_items.count_documents({"issue_url": {"$ne": None}}) == before + 2
    assert db.audit.find_one({"action": "migration.export_azure_boards"})["detail"]["project"] == "p"


def test_csv_and_issue_body_units():
    plan = {"name": "Shop to .NET 10", "target_framework": "net10.0"}
    item = {"wave": 1, "kind": "entry_point", "title": "Orders.Create", "project": "Web/Web.csproj", "strategy": "in_place", "recipe": "mvc", "estimate_days": 0.5,
            "status": "todo", "detail": {"route": "/Orders/Create", "verbs": ["POST"], "auth": "authenticated", "touches": ["write Orders"], "file": "Web/C.cs", "line": 9}}
    assert "/Orders/Create" in to_csv(plan, [item]) and "write Orders" in to_csv(plan, [item])
    body = issue_body(plan, item)
    assert "`POST /Orders/Create`" in body and "**Database:** write Orders" in body and "`Web/C.cs:9`" in body
    with pytest.raises(Exception):
        asyncio.run(create_github_issues("bad repo", plan, [item], []))
