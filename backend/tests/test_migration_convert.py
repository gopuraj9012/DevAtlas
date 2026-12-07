"""Migration assistant phase 3: .NET 10 scaffolder, config/route/filter/DI/bundle converters, build-fix helpers, convert runs."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from migration_assistant import net10, runner

H = "headers"
FIXTURE = Path(__file__).parent / "fixtures" / "shop_net48"
PROJECTS = [{"path": "Shop.Core/Shop.Core.csproj", "kind": "Class library"},
            {"path": "Shop.Web/Shop.Web.csproj", "kind": "ASP.NET MVC 5 app"},
            {"path": "Shop.Service/Shop.Service.csproj", "kind": "Windows service"}]


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8-sig").replace("\r\n", "\n")


# ------------------------------------------------------------------ 3.3 config

def test_config_to_json_hides_secrets_and_ignores_comments():
    data, notes, facts = net10.config_to_json(_read(FIXTURE / "Shop.Web/Web.config"))
    assert data["AppSettings"] == {"Currency": "EUR", "PaymentApiKey": net10.PLACEHOLDER}   # webpages:* dropped
    assert data["ConnectionStrings"] == {"ShopDb": f"Server=.;Database=Shop;User Id=shop;Password={net10.PLACEHOLDER};"}
    assert "Commented" not in json.dumps(data) and "Sup3rSecret" not in json.dumps(data) and "pk_live" not in json.dumps(data)
    assert facts == {"auth": "forms", "login_url": "~/Account/Login"}
    assert any("PaymentApiKey" in n for n in notes) and any("ShopDb" in n for n in notes)


def test_transform_becomes_environment_settings():
    out = net10.transform_to_json(_read(FIXTURE / "Shop.Web/Web.Release.config"))
    assert out == {"AppSettings": {"Currency": "USD"}, "ConnectionStrings": {"ShopDb": "Server=prod;Database=Shop;Integrated Security=True"}}
    secret = '<configuration xmlns:xdt="x"><appSettings><add key="ApiToken" value="abc" xdt:Transform="SetAttributes"/></appSettings></configuration>'
    assert net10.transform_to_json(secret) == {"AppSettings": {"ApiToken": net10.PLACEHOLDER}}


# ------------------------------------------------------------------ 3.2 Program.cs inputs

def test_routes_filters_and_di():
    routes, notes = net10.parse_routes(_read(FIXTURE / "Shop.Web/App_Start/RouteConfig.cs"))
    assert routes == [{"name": "Default", "pattern": "{controller}/{action}/{id?}", "defaults": [("controller", '"Home"'), ("action", '"Index"')], "constraints": None}]
    assert any("IgnoreRoute" in n for n in notes) and any("MapControllers" in n for n in notes)
    assert net10.parse_api_route(_read(FIXTURE / "Shop.Web/App_Start/WebApiConfig.cs")) == "api/{controller}/{id}"

    filters, fnotes = net10.parse_filters(_read(FIXTURE / "Shop.Web/App_Start/FilterConfig.cs"))
    assert filters == ["new global::Shop.Web.Filters.TimingAttribute()"]
    assert any("UseExceptionHandler" in n for n in fnotes)

    usings: set[str] = set()
    regs, dnotes = net10.parse_di({"App_Start/UnityConfig.cs": _read(FIXTURE / "Shop.Web/App_Start/UnityConfig.cs")}, usings)
    assert regs == [("Transient", "IOrderService", "OrderService")]
    assert usings == {"Shop.Core"} and dnotes
    autofac = "b.RegisterType<Repo>().As<IRepo>().SingleInstance(); k.Bind<IClock>().To<Clock>().InRequestScope();"
    assert net10.parse_di({"x.cs": autofac})[0] == [("Singleton", "IRepo", "Repo"), ("Scoped", "IClock", "Clock")]


def test_package_map():
    pkgs = [("Microsoft.AspNet.Mvc", "5.2.9"), ("EntityFramework", "6.4.4"), ("Newtonsoft.Json", "12.0.2"), ("jQuery", "3.4.1"),
            ("Microsoft.AspNet.WebApi.Client", "5.2.9"), ("Vendor.Thing", "1.0")]
    kept, notes = net10.map_packages(pkgs, ["System.Configuration", "System.Drawing"], {"a.cs": "using System.Configuration;"})
    ids = dict(kept)
    assert ids["EntityFramework"] == "6.5.1" and ids["Newtonsoft.Json"] == "13.0.3" and ids["Vendor.Thing"] == "1.0"
    assert "Microsoft.AspNet.Mvc" not in ids and "jQuery" not in ids and "Microsoft.AspNet.WebApi.Client" not in ids
    assert "System.Configuration.ConfigurationManager" in ids   # used in the code
    assert not any("Drawing" in k for k in ids)                  # referenced but unused: not mapped
    assert any("Vendor.Thing" in n and "check" in n for n in notes)


# ------------------------------------------------------------------ 3.6 Razor

def test_bundles_become_tags():
    bundles = net10.parse_bundles(_read(FIXTURE / "Shop.Web/App_Start/BundleConfig.cs"))
    assert bundles == {"~/bundles/app": ["~/Scripts/app.js"], "~/content/css": ["~/Content/Site.css"]}
    files = ["Scripts/jquery-3.4.1.js", "Scripts/jquery-3.4.1.min.js", "Scripts/jquery-3.4.1.slim.js", "Scripts/app.js", "Content/Site.css"]
    assert net10.expand_bundle(["~/Scripts/jquery-{version}.js"], files) == ["Scripts/jquery-3.4.1.js"]
    view = '@model System.Web.Mvc.HandleErrorInfo\n@using System.Web.Optimization\n@Styles.Render("~/Content/css")\n@Scripts.Render("~/bundles/app")\n@if (Request.IsAuthenticated) { @Html.Action("Menu") }\n'
    out, notes = net10.convert_view(view, bundles, files)
    assert '<link rel="stylesheet" href="~/Content/Site.css" asp-append-version="true" />' in out
    assert '<script src="~/Scripts/app.js" asp-append-version="true"></script>' in out
    assert "HandleErrorInfo" not in out and "System.Web" not in out and "User.Identity.IsAuthenticated" in out
    assert any("view components" in n for n in notes)


# ------------------------------------------------------------------ 3.1 / 3.7 scaffold

def test_scaffold_shop_solution(tmp_path):
    base = tmp_path / "shop"
    shutil.copytree(FIXTURE, base)
    made = net10.scaffold(base, PROJECTS)
    by = {r["project"]: r for r in made}
    assert {by[p["path"]]["shape"] for p in PROJECTS} == {"library", "web", "worker"}
    out = base / net10.OUT_DIR

    web = out / "Shop.Web"
    csproj = _read(web / "Shop.Web.csproj")
    assert '<Project Sdk="Microsoft.NET.Sdk.Web">' in csproj and "<TargetFramework>net10.0</TargetFramework>" in csproj
    assert "Shop.Core.csproj" in csproj and "Microsoft.AspNet.Mvc" not in csproj and "Unity" not in csproj
    program = _read(web / "Program.cs")
    for bit in ("AddControllersWithViews", 'pattern: "{controller}/{action}/{id?}"', "MapControllers", "global::Shop.Web.Filters.TimingAttribute",
                "AddTransient<IOrderService, OrderService>", "using Shop.Core;", "UseExceptionHandler", "CookieAuthenticationDefaults", "/Account/Login"):
        assert bit in program, bit
    settings = json.loads((web / "appsettings.json").read_text(encoding="utf-8"))
    assert settings["AppSettings"]["Currency"] == "EUR" and "Sup3rSecret" not in json.dumps(settings)
    assert json.loads((web / "appsettings.Production.json").read_text(encoding="utf-8"))["AppSettings"]["Currency"] == "USD"
    assert (web / "wwwroot/Content/Site.css").is_file() and (web / "wwwroot/Scripts/app.js").is_file()
    assert "asp-append-version" in _read(web / "Views/Shared/_Layout.cshtml")
    assert (web / "Views/_ViewImports.cshtml").is_file() and (web / "Controllers/HomeController.cs").is_file()
    for gone in ("Global.asax.cs", "App_Start/RouteConfig.cs", "App_Start/UnityConfig.cs", "Properties/AssemblyInfo.cs", "Web.config"):
        assert not (web / gone).exists(), gone

    svc = out / "Shop.Service"
    assert "Microsoft.NET.Sdk.Worker" in _read(svc / "Shop.Service.csproj")
    assert "AddWindowsService" in _read(svc / "Program.cs") and "ServiceBaseAdapter" in _read(svc / "Program.cs")
    assert "net10.0" in _read(out / "Shop.Core/Shop.Core.csproj")

    for r in made:
        r["_base"] = str(base)
    assert set(net10.build_targets(made)) == {"src.net10/Shop.Web/Shop.Web.csproj", "src.net10/Shop.Service/Shop.Service.csproj"}
    assert all(p.is_file() for p in [FIXTURE / "Shop.Web/Global.asax.cs"]), "the fixture must not change"


def test_unsupported_kinds_are_skipped(tmp_path):
    (tmp_path / "Forms").mkdir()
    (tmp_path / "Forms/Forms.csproj").write_text("<Project />", encoding="utf-8")
    r = net10.scaffold(tmp_path, [{"path": "Forms/Forms.csproj", "kind": "WCF service"}])[0]
    assert r["skipped"] and "phase 6" in r["notes"][0]                                   # Web Forms apps are converted since 5.2


# ------------------------------------------------------------------ 3.9 build-fix helpers

def test_parse_errors_and_rule_fix(tmp_path):
    f = tmp_path / net10.OUT_DIR / "Web/Controllers/A.cs"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"\xef\xbb\xbfusing System;\r\nusing System.Web.Mvc.Html;\r\nnamespace W { class A {} }\r\n")
    out = (f"{f}(2,18): error CS0234: The type or namespace name 'Html' does not exist in the namespace 'System.Web.Mvc' [{tmp_path}\\x.csproj]\n"
           f"{f}(2,18): error CS0234: The type or namespace name 'Html' does not exist in the namespace 'System.Web.Mvc' [{tmp_path}\\y.csproj]\n"
           f"{f}(3,20): error CS0103: The name 'x' does not exist\n  some warning line\n")
    errs = runner.parse_errors(out, tmp_path)
    assert [(e["file"], e["line"], e["code"]) for e in errs] == [("src.net10/Web/Controllers/A.cs", 2, "CS0234"), ("src.net10/Web/Controllers/A.cs", 3, "CS0103")]
    assert runner._fix_error(tmp_path, errs[0]) is True
    assert f.read_bytes() == b"\xef\xbb\xbfusing System;\r\nnamespace W { class A {} }\r\n"   # BOM and CRLF kept
    assert runner._fix_error(tmp_path, {**errs[1], "line": 2}) is False                   # not a rule it knows
    outside = tmp_path / "Old.cs"
    outside.write_text("using System.Web;\n", encoding="utf-8")
    assert runner._fix_error(tmp_path, {"file": "Old.cs", "line": 1, "code": "CS0234", "message": ""}) is False   # never outside src.net10/


# ------------------------------------------------------------------ API: convert run and build-fix items

def _texts(root: Path) -> dict[str, str]:
    out = {}
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".cs", ".csproj", ".config", ".sln", ".cshtml", ".asax"):
            out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8-sig")
    return out


@pytest.fixture(scope="module")
def convert_ctx(client, maintainer, db, tmp_path_factory):
    root = tmp_path_factory.mktemp("convert")
    src = root / "shop"
    shutil.copytree(FIXTURE, src)
    old = {k: os.environ.get(k) for k in ("LOCAL_IMPORT_ROOTS", "MIGRATION_WORKSPACE")}
    os.environ["LOCAL_IMPORT_ROOTS"] = str(root)
    os.environ["MIGRATION_WORKSPACE"] = str(root / "ws")
    files = _texts(src)
    r = client.post("/api/ingest", json={"files": [{"path": k, "content": v} for k, v in files.items()]}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = next(p["slug"] for p in r.json()["projects"] if p["name"] == "Shop.Web")
    plan = client.post("/api/migration/plans", json={"project": slug}, **{H: maintainer[H]}).json()
    assert client.post(f"/api/migration/plans/{plan['id']}/generate", json={}, **{H: maintainer[H]}).status_code == 200
    yield {"plan": plan, "src": src}
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
    for coll in ("migration_plans", "migration_items", "transformation_runs"):
        db[coll].delete_many({})


def _wait(client, rid, headers, seconds=90):
    for _ in range(seconds * 4):
        run = client.get(f"/api/migration/runs/{rid}", headers=headers).json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.25)
    raise AssertionError(f"run {rid} did not finish: {run}")


def test_convert_run_api(client, maintainer, member, convert_ctx):
    pid, src = convert_ctx["plan"]["id"], convert_ctx["src"]
    body = {"source_path": str(src), "steps": ["scaffold"], "build": False}
    r = client.post(f"/api/migration/plans/{pid}/runs", json=body, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    run = _wait(client, r.json()["id"], maintainer[H])
    assert run["status"] == "succeeded", run
    assert run["kind"] == "convert" and run["base_branch"] is None
    n = run["net10"]
    assert "src.net10/Shop.Web/Shop.Web.csproj" in n["net10_targets"]
    assert {p["shape"] for p in n["net10_projects"]} >= {"web"}
    assert "src.net10/Shop.Web/Program.cs" in run["diff"] and "Sup3rSecret" not in run["diff"]
    assert not (src / net10.OUT_DIR).exists(), "the source folder must not change"

    # a later run can start from this run's branch; a bad base is refused
    bad = client.post(f"/api/migration/plans/{pid}/runs", json={**body, "base_run_id": "0" * 24}, **{H: maintainer[H]})
    assert bad.status_code == 400
    again = client.post(f"/api/migration/plans/{pid}/runs", json={**body, "steps": ["characterize"], "base_run_id": run["id"]}, **{H: maintainer[H]})
    assert again.status_code == 200, again.text
    second = _wait(client, again.json()["id"], maintainer[H])
    assert second["base_branch"] == run["branch"] and second["status"] in ("succeeded", "no_changes")
    assert any("import recordings first" in n for r in second["results"] for n in r["notes"])   # 4.4 needs old-app recordings


def test_build_leftovers_become_work_items(client, maintainer, member, convert_ctx, monkeypatch):
    from migration_assistant import api as ma_api
    pid, src = convert_ctx["plan"]["id"], convert_ctx["src"]

    def fake_loop(run_id, wt, base, targets):
        errs = [{"line": 3, "code": "CS0246", "message": "The type or namespace name 'Foo' could not be found"},
                {"line": 9, "code": "CS0103", "message": "The name 'Session' does not exist"}]
        return {"build": {"ok": False, "errors": ["x"], "error_count": 2, "seconds": 0.1, "targets": targets, "rounds": 1},
                "leftovers": [{"file": "src.net10/Shop.Web/Controllers/HomeController.cs", "errors": errs, "count": 2}], "fixed_files": [], "notes": ["2 left"]}
    monkeypatch.setattr(ma_api.runner, "build_fix_loop", fake_loop)
    r = client.post(f"/api/migration/plans/{pid}/runs", json={"source_path": str(src), "steps": ["scaffold", "build_fix"], "build": False}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    run = _wait(client, r.json()["id"], maintainer[H])
    assert run["status"] == "build_failed", run
    assert run["net10"]["leftovers"][0]["count"] == 2
    items = [i for i in client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json() if i["kind"] == "build_fix"]
    assert len(items) == 1
    it = items[0]
    assert it["source"] == "build" and "Shop.Web/Controllers/HomeController.cs" in it["title"] and it["estimate_days"] == 0.5
    assert it["detail"]["codes"] == ["CS0103", "CS0246"] and it["detail"]["run_id"] == run["id"] and it["project"] == "Shop.Web/Shop.Web.csproj"

    # the next run replaces open build items instead of piling them up
    r2 = client.post(f"/api/migration/plans/{pid}/runs", json={"source_path": str(src), "steps": ["scaffold", "build_fix"], "build": False}, **{H: maintainer[H]})
    _wait(client, r2.json()["id"], maintainer[H])
    items = [i for i in client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json() if i["kind"] == "build_fix"]
    assert len(items) == 1 and items[0]["detail"]["run_id"] == r2.json()["id"]


# ------------------------------------------------------------------ the real analyzer (skipped when it isn't built)

def test_analyzer_convert_command(tmp_path, monkeypatch):
    import roslyn
    monkeypatch.delenv("ROSLYN_DISABLED", raising=False)
    roslyn.analyzer_command.cache_clear()
    cmd = roslyn.analyzer_command()
    roslyn.analyzer_command.cache_clear()
    if not cmd:
        pytest.skip("Roslyn analyzer is not built")
    base = tmp_path / "shop"
    shutil.copytree(FIXTURE, base)
    net10.scaffold(base, PROJECTS)
    out = tmp_path / "convert.json"
    p = subprocess.run([*cmd, "convert", str(base / net10.OUT_DIR), "--rules", "mvc,webapi,config,httpcontext", "--api-route", "api/{controller}/{id}",
                        "-o", str(out)], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert rep["files_changed"] >= 3 and rep["changes"]
    home = _read(base / net10.OUT_DIR / "Shop.Web/Controllers/HomeController.cs")
    assert "using Microsoft.AspNetCore.Mvc;" in home and "System.Web" not in home
    assert "HttpNotFound(" not in home and "JsonRequestBehavior" not in home and "ResponseCache" in home
    api = _read(base / net10.OUT_DIR / "Shop.Web/Controllers/OrdersApiController.cs")
    assert "ControllerBase" in api and "[ApiController" in api and "IHttpActionResult" not in api
    svc = _read(base / net10.OUT_DIR / "Shop.Core/OrderService.cs")
    assert "AppConfig" in svc and "ConfigurationManager" not in svc
