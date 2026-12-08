"""Migration assistant phase 2: project converter, runner (worktree and snapshot), run API, code-fix command."""
import json
import os
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from migration_assistant import convert, runner

H = "headers"
OLD_WEB = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" DefaultTargets="Build" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup>
    <ProjectTypeGuids>{349c5851-65df-11da-9384-00065b846f21};{fae04ec0-301f-11d3-bf4b-00c04f79efbc}</ProjectTypeGuids>
    <OutputType>Library</OutputType>
    <RootNamespace>Shop.Web</RootNamespace>
    <AssemblyName>Shop.Web</AssemblyName>
    <TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion>
  </PropertyGroup>
  <ItemGroup>
    <Reference Include="System" />
    <Reference Include="System.Web" />
    <Reference Include="System.Web.Mvc, Version=5.2.9.0">
      <HintPath>..\\packages\\Microsoft.AspNet.Mvc.5.2.9\\lib\\net45\\System.Web.Mvc.dll</HintPath>
    </Reference>
    <Reference Include="Vendor.Pdf">
      <HintPath>..\\lib\\Vendor.Pdf.dll</HintPath>
    </Reference>
  </ItemGroup>
  <ItemGroup>
    <Compile Include="Controllers\\HomeController.cs" />
    <Compile Include="Properties\\AssemblyInfo.cs" />
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="..\\Core\\Core.csproj" />
  </ItemGroup>
  <Target Name="EnsureNuGetPackageBuildImports" BeforeTargets="PrepareForBuild"><Error Text="x" /></Target>
  <Target Name="CopyLicense" AfterTargets="Build"><Copy SourceFiles="license.txt" DestinationFolder="$(OutDir)" /></Target>
</Project>"""
PACKAGES = '<?xml version="1.0"?><packages><package id="Microsoft.AspNet.Mvc" version="5.2.9" targetFramework="net472" /><package id="Analyzers.X" version="1.0" developmentDependency="true" /></packages>'
OLD_LIB = """<Project ToolsVersion="4.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><TargetFrameworkVersion>v3.5</TargetFrameworkVersion><AssemblyName>Shop.Core</AssemblyName></PropertyGroup>
  <ItemGroup><Compile Include="Order.cs" /></ItemGroup>
</Project>"""


# ------------------------------------------------------------------ 2.2-2.4 converter

def test_to_sdk_style_web_project():
    files = ["Shop.Web.csproj", "Controllers/HomeController.cs", "Properties/AssemblyInfo.cs", "Old/Unused.cs", "obj/x.cs", "packages.config"]
    text, notes = convert.to_sdk_style(OLD_WEB, "Web/Shop.Web.csproj", files, PACKAGES)
    assert text.startswith(f'<Project Sdk="{convert.SYSTEMWEB_SDK}">')
    assert "<TargetFramework>net472</TargetFramework>" in text
    assert '<PackageReference Include="Microsoft.AspNet.Mvc" Version="5.2.9" />' in text
    assert '<PackageReference Include="Analyzers.X" Version="1.0" PrivateAssets="all" />' in text
    assert "Microsoft.NETFramework.ReferenceAssemblies" in text
    assert '<Reference Include="System.Web" />' in text and '<Reference Include="System" />' not in text
    assert "<HintPath>..\\lib\\Vendor.Pdf.dll</HintPath>" in text and "packages\\Microsoft.AspNet.Mvc" not in text
    assert '<Compile Remove="Old\\Unused.cs" />' in text and "obj" not in text.split("Compile Remove")[-1].split("/>")[0]
    assert "<GenerateAssemblyInfo>false</GenerateAssemblyInfo>" in text and "<OutputType>" not in text
    assert "CopyLicense" in text and "EnsureNuGetPackageBuildImports" not in text and "ns0:" not in text and "xmlns" not in text
    assert '<ProjectReference Include="..\\Core\\Core.csproj" />' in text
    assert any("not in the old project" in n for n in notes) and any("PackageReference" in n for n in notes)
    assert convert.to_sdk_style(text, "Web/Shop.Web.csproj", files)[1] == ["Already an SDK-style project."]


def test_retarget_and_multitarget():
    new, changed = convert.retarget(OLD_LIB)
    assert changed and "<TargetFrameworkVersion>v4.8</TargetFrameworkVersion>" in new and 'ToolsVersion="15.0"' in new
    assert convert.retarget('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net461</TargetFramework></PropertyGroup></Project>')[0].count("net48") == 1
    cfg, did = convert.retarget_config('<configuration><startup><supportedRuntime version="v2.0.50727"/></startup><system.web><compilation targetFramework="4.5" /></system.web></configuration>')
    assert did and 'sku=".NETFramework,Version=v4.8"' in cfg and 'targetFramework="4.8"' in cfg
    assert convert.retarget_packages_config(PACKAGES)[0].count('targetFramework="net48"') == 1
    lib = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net48</TargetFramework></PropertyGroup></Project>'
    assert "<TargetFrameworks>net48;netstandard2.0</TargetFrameworks>" in convert.multitarget(lib)[0]
    exe = lib.replace("</TargetFramework>", "</TargetFramework><OutputType>Exe</OutputType>")
    assert convert.multitarget(exe) == (exe, False)
    assert convert.multitarget(OLD_LIB) == (OLD_LIB, False)


# ------------------------------------------------------------------ 2.1 runner

def _write(root: Path, files: dict) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


SOURCE = {"Shop.sln": "Microsoft Visual Studio Solution File\n", "Core/Core.csproj": OLD_LIB, "Core/Order.cs": "namespace Shop.Core { public class Order {} }\n",
          "Core/Stray.cs": "class Stray {}\n", "Core/app.config": '<configuration><startup><supportedRuntime version="v2.0.50727"/></startup></configuration>'}


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("MIGRATION_WORKSPACE", str(tmp_path / "ws"))
    return tmp_path


def test_runner_snapshot_mode_never_touches_source(workspace):
    src = workspace / "src"
    _write(src, SOURCE)
    before = {p: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    info = runner.prepare("r1", "shop", src, "migration/shop/r1")
    assert info["mode"] == "snapshot" and info["prefix"] == ""
    wt = Path(info["worktree"])
    res = runner.apply_steps("r1", wt, "", [{"path": "Core/Core.csproj", "kind": "Class library", "library_ok": True}],
                             ["retarget", "sdk_style", "multitarget"], [], None)
    assert [r["step"] for r in res] == ["retarget", "sdk_style", "multitarget"]
    assert "Core/app.config" in res[0]["changed"]
    proj = (wt / "Core/Core.csproj").read_text(encoding="utf-8")
    assert "<TargetFrameworks>net48;netstandard2.0</TargetFrameworks>" in proj and '<Compile Remove="Stray.cs" />' in proj
    c = runner.commit("r1", wt, "prepare")
    assert c["commit"] and c["files"] == 2 and "Sdk=" in c["diff"]
    assert "Core.csproj" in runner.patch(info)
    assert {p: p.read_bytes() for p in src.rglob("*") if p.is_file()} == before, "the source folder must not change"
    assert not (src / ".git").exists()
    runner.discard(info, "migration/shop/r1")
    assert not wt.exists()
    # a second run reuses the snapshot
    info2 = runner.prepare("r2", "shop", src, "migration/shop/r2")
    assert info2["base"] == info["base"]
    assert "making a snapshot" in " ".join(runner.LIVE["r1"]) and "making a snapshot" not in " ".join(runner.LIVE["r2"])


def test_runner_worktree_mode_uses_a_branch(workspace):
    repo = workspace / "repo"
    _write(repo, {f"app/{k}": v for k, v in SOURCE.items()})
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", *runner.GIT_ID, *args], cwd=repo, check=True, capture_output=True)
    (repo / "app/Core/Order.cs").write_text("// my uncommitted edit\n", encoding="utf-8")
    info = runner.prepare("w1", "shop", repo / "app", "migration/shop/w1")
    assert info["mode"] == "worktree" and info["prefix"] == "app"
    wt = Path(info["worktree"])
    runner.apply_steps("w1", wt, "app", [{"path": "Core/Core.csproj", "kind": "Class library"}], ["sdk_style"], [], None)
    assert runner.commit("w1", wt, "prepare")["commit"]
    assert (repo / "app/Core/Order.cs").read_text(encoding="utf-8") == "// my uncommitted edit\n"
    assert not convert.is_sdk_style((repo / "app/Core/Core.csproj").read_text(encoding="utf-8"))
    branches = subprocess.run(["git", "branch", "--list", "migration/*"], cwd=repo, capture_output=True, text=True).stdout
    assert "migration/shop/w1" in branches
    assert "uncommitted changes" in " ".join(runner.LIVE["w1"])
    assert runner.remote_github(str(repo)) is None
    runner.discard(info, "migration/shop/w1")
    assert "migration/shop/w1" not in subprocess.run(["git", "branch"], cwd=repo, capture_output=True, text=True).stdout


# ------------------------------------------------------------------ run API

PLAN_FILES = {
    "Shop.sln": 'Project("{FAE}") = "Core", "Core\\Core.csproj", "{1}"\nEndProject\nProject("{FAE}") = "Web", "Web\\Web.csproj", "{2}"\nEndProject\n',
    "Core/Core.csproj": OLD_LIB,
    "Core/Order.cs": "namespace Shop.Core { public class Order { public int Id { get; set; } } }",
    "Web/Web.csproj": OLD_WEB.replace("..\\\\Core", "..\\Core"),
    "Web/packages.config": PACKAGES,
    "Web/Controllers/HomeController.cs": "using System.Web.Mvc;\nnamespace Shop.Web.Controllers { public class HomeController : Controller { public ActionResult Index() { return View(); } } }",
}


@pytest.fixture(scope="module")
def run_ctx(client, maintainer, db, tmp_path_factory):
    root = tmp_path_factory.mktemp("runs")
    src = root / "shop"
    _write(src, PLAN_FILES)
    old = {k: os.environ.get(k) for k in ("LOCAL_IMPORT_ROOTS", "MIGRATION_WORKSPACE")}
    os.environ["LOCAL_IMPORT_ROOTS"] = str(root)
    os.environ["MIGRATION_WORKSPACE"] = str(root / "ws")
    r = client.post("/api/ingest", json={"files": [{"path": k, "content": v} for k, v in PLAN_FILES.items()]}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = next(p["slug"] for p in r.json()["projects"] if p["name"] == "Web")
    plan = client.post("/api/migration/plans", json={"project": slug}, **{H: maintainer[H]}).json()
    yield {"codebase": cb, "plan": plan, "src": src, "root": root}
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


def _wait(client, rid, headers, seconds=60):
    for _ in range(seconds * 4):
        run = client.get(f"/api/migration/runs/{rid}", headers=headers).json()
        if run["status"] not in ("queued", "running"):
            return run
        time.sleep(0.25)
    raise AssertionError(f"run {rid} did not finish: {run}")


def test_run_api_end_to_end(client, maintainer, member, run_ctx):
    pid, src = run_ctx["plan"]["id"], run_ctx["src"]
    body = {"source_path": str(src), "steps": ["sdk_style", "retarget"], "build": False}
    assert client.post(f"/api/migration/plans/{pid}/runs", json=body, **{H: maintainer[H]}).status_code == 409   # not generated yet
    assert client.post(f"/api/migration/plans/{pid}/generate", json={}, **{H: maintainer[H]}).status_code == 200
    assert client.post(f"/api/migration/plans/{pid}/runs", json=body, **{H: member[H]}).status_code == 403
    outside = {**body, "source_path": str(Path.home())}
    assert client.post(f"/api/migration/plans/{pid}/runs", json=outside, **{H: maintainer[H]}).status_code == 403
    assert client.post(f"/api/migration/plans/{pid}/runs", json={**body, "steps": ["rm -rf"]}, **{H: maintainer[H]}).status_code == 422

    r = client.post(f"/api/migration/plans/{pid}/runs", json=body, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    started = r.json()
    assert started["branch"].startswith("migration/") and set(started["projects"]) == {"Core/Core.csproj", "Web/Web.csproj"}
    run = _wait(client, started["id"], maintainer[H])
    assert run["status"] == "succeeded", run
    assert run["workspace"]["mode"] == "snapshot" and run["files_changed"] >= 3
    assert "MSBuild.SDK.SystemWeb" in run["diff"] and "$ git worktree add" in run["log"]
    assert not convert.is_sdk_style((src / "Web/Web.csproj").read_text(encoding="utf-8")), "the source folder must not change"
    assert (src / "Web/packages.config").exists()

    runs = client.get(f"/api/migration/plans/{pid}/runs", **{H: member[H]}).json()
    assert runs[0]["id"] == started["id"] and "diff" not in runs[0]
    plan = client.get(f"/api/migration/plans/{pid}", **{H: member[H]}).json()
    assert plan["source_path"] == str(src.resolve())
    patch = client.get(f"/api/migration/runs/{started['id']}/patch", **{H: member[H]})
    assert patch.status_code == 200 and "Subject:" in patch.text and "Web.csproj" in patch.text
    pr = client.post(f"/api/migration/runs/{started['id']}/pull-request", json={}, **{H: maintainer[H]})
    assert pr.status_code == 409 and "patch" in pr.json()["detail"]
    assert client.post(f"/api/migration/runs/{started['id']}/discard", **{H: member[H]}).status_code == 403
    d = client.post(f"/api/migration/runs/{started['id']}/discard", **{H: maintainer[H]})
    assert d.status_code == 200 and d.json()["status"] == "discarded"
    assert not Path(run["workspace"]["worktree"]).exists()
    assert client.get(f"/api/migration/runs/{started['id']}/patch", **{H: member[H]}).status_code == 404

    # a run with nothing left to change says so
    again = client.post(f"/api/migration/plans/{pid}/runs", json={**body, "steps": ["multitarget"]}, **{H: maintainer[H]}).json()
    assert _wait(client, again["id"], maintainer[H])["status"] == "no_changes"


def test_pull_request_pushes_and_opens_draft(client, maintainer, run_ctx, monkeypatch, db):
    """A worktree run with a GitHub origin: push the branch, open a draft PR, mark linked items in review."""
    from bson import ObjectId
    import migration_assistant.api as ma_api

    pid = run_ctx["plan"]["id"]
    item = db.migration_items.find_one({"plan_id": ObjectId(pid)})
    rid = db.transformation_runs.insert_one({"plan_id": ObjectId(pid), "status": "succeeded", "commit": "abc", "branch": "migration/shop/x", "steps": ["sdk_style"],
                                             "item_ids": [str(item["_id"])], "results": [{"step": "sdk_style", "changed": ["a"], "notes": ["n"]}], "build": {"ok": True},
                                             "workspace": {"mode": "worktree", "repo": str(run_ctx["root"]), "worktree": str(run_ctx["root"]), "base": "x"},
                                             "started_at": None}).inserted_id
    pushed, posted = [], []
    origin = {"url": "git@github.com:acme/shop.git"}
    monkeypatch.setattr(ma_api.runner, "remote_url", lambda repo: origin["url"])
    monkeypatch.setattr(ma_api.runner, "default_branch", lambda repo: "main")
    monkeypatch.setattr(ma_api.runner, "_git", lambda run_id, args, cwd, check=True: pushed.append(args))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert client.post(f"/api/migration/runs/{rid}/pull-request", json={}, **{H: maintainer[H]}).status_code == 503
    assert pushed == []                                                    # the token is checked before pushing
    origin["url"] = "https://gitlab.com/acme/shop.git"
    assert client.post(f"/api/migration/runs/{rid}/pull-request", json={}, **{H: maintainer[H]}).status_code == 409
    origin["url"] = "git@github.com:acme/shop.git"
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    real = ma_api.integrations.open_pull_request

    async def fake(remote, head, base, title, body):
        def handler(req):
            posted.append((str(req.url), json.loads(req.content)))
            return httpx.Response(201, json={"html_url": "https://github.com/acme/shop/pull/7"})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await real(remote, head, base, title, body, client=c)

    monkeypatch.setattr(ma_api, "open_pr", fake)
    r = client.post(f"/api/migration/runs/{rid}/pull-request", json={}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    assert r.json()["pr_url"] == "https://github.com/acme/shop/pull/7"
    assert pushed == [["push", "-u", "origin", "migration/shop/x"]]
    assert posted[0][0] == "https://api.github.com/repos/acme/shop/pulls" and posted[0][1]["draft"] is True and posted[0][1]["base"] == "main"
    it = db.migration_items.find_one({"_id": item["_id"]})
    assert it["status"] == "in_review" and it["pr_url"].endswith("/pull/7")


# ------------------------------------------------------------------ 2.5 code fixes (needs the built analyzer)

def test_analyzer_fix_command(tmp_path, monkeypatch):
    import roslyn
    monkeypatch.delenv("ROSLYN_DISABLED", raising=False)
    roslyn.analyzer_command.cache_clear()
    cmd = roslyn.analyzer_command()
    roslyn.analyzer_command.cache_clear()
    if not cmd:
        pytest.skip("Roslyn analyzer is not built")
    _write(tmp_path, {"Lib/Lib.csproj": OLD_LIB.replace("Order.cs", "Svc.cs"), "Lib/Svc.cs": """using System.Configuration;
using System.Web;
namespace Lib {
  public class Svc {
    public string User() { return HttpContext.Current.User.Identity.Name; }
    public string Conn() { return ConfigurationManager.AppSettings["ShopDb"]; }
  }
}
"""})
    out = tmp_path / "fix.json"
    p = subprocess.run([*cmd, "fix", str(tmp_path), "--rules", "httpcontext,appsettings", "-o", str(out)], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert {c["rule"] for c in rep["changes"]} == {"httpcontext", "appsettings"}
    code = (tmp_path / "Lib/Svc.cs").read_text(encoding="utf-8")
    assert "HttpContextShim.Current" in code and "AppSettings.ShopDb" in code and "using DevAtlas.Migration;" in code
    assert (tmp_path / "Lib/DevAtlas.Migration/AppSettings.cs").exists()


def test_runner_keeps_bom_and_line_endings(workspace):
    src = workspace / "src"
    _write(src, {"Core/Core.csproj": OLD_LIB, "Core/Order.cs": "class Order {}\n"})
    (src / "Core/Web.config").write_bytes(b"\xef\xbb\xbf<configuration>\r\n  <system.web><compilation targetFramework=\"4.5\" /></system.web>\r\n</configuration>\r\n")
    info = runner.prepare("b1", "bom", src, "migration/bom/b1")
    wt = Path(info["worktree"])
    runner.apply_steps("b1", wt, "", [{"path": "Core/Core.csproj", "kind": "Class library"}], ["retarget"], [], None)
    raw = (wt / "Core/Web.config").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and raw.count(b"\r\n") == 3 and b'targetFramework="4.8"' in raw
    runner.discard(info, "migration/bom/b1")
