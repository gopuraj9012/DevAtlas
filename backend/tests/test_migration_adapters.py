"""Migration assistant phase 4.6: System.Web adapters (remote session and authentication), plus the phase-2 fixes the pilot needed."""
import shutil
from pathlib import Path

from migration_assistant import adapters, convert, net10

FIXTURE = Path(__file__).parent / "fixtures" / "shop_net48"
PROJECTS = [{"path": "Shop.Core/Shop.Core.csproj", "kind": "Class library", "library_ok": True},
            {"path": "Shop.Web/Shop.Web.csproj", "kind": "ASP.NET MVC 5 app"},
            {"path": "Shop.Service/Shop.Service.csproj", "kind": "Windows service"}]

PROGRAM = """using Microsoft.AspNetCore.Builder;

var builder = WebApplication.CreateBuilder(args);
builder.Services.AddControllersWithViews();

var app = builder.Build();

app.UseStaticFiles();
app.UseRouting();
app.UseAuthorization();

app.MapControllerRoute(
    name: "default",
    pattern: "{controller=Home}/{action=Index}/{id?}");
app.MapGet("/ping", () => "pong");
app.MapControllers();

app.Run();
"""


def test_session_keys(tmp_path):
    (tmp_path / "Controllers").mkdir()
    (tmp_path / "Controllers/CartController.cs").write_text('Session["Cart"] = cart; var n = (int)Session["Count"]; Session.Remove("Old");', encoding="utf-8")
    (tmp_path / "Views").mkdir()
    (tmp_path / "Views/x.cshtml").write_text('@Session["UserName"]', encoding="utf-8")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/skip.cs").write_text('Session["Nope"]', encoding="utf-8")
    assert adapters.session_keys(tmp_path) == ["Cart", "Count", "Old", "UserName"]


def test_new_program():
    text, notes = adapters.new_program(PROGRAM, ["Cart"])
    assert not notes
    assert text.index("AddSystemWebAdapters()") < text.index("var app = builder.Build();")
    assert 'options.RegisterKey<string>("Cart");' in text and ".AddRemoteAppClient(" in text and ".AddAuthenticationClient(true)" in text
    assert "AddWrappedAspNetCoreSession()" in text and 'builder.Configuration["RemoteApp:ApiKey"]' in text
    assert text.index("app.UseAuthorization();") < text.index("app.UseSystemWebAdapters();") < text.index("app.MapControllerRoute(")
    assert 'pattern: "{controller=Home}/{action=Index}/{id?}").RequireSystemWebAdapterSession();' in text
    assert "app.MapControllers().RequireSystemWebAdapterSession();" in text and 'app.MapGet("/ping", () => "pong");' in text
    assert "using Microsoft.AspNetCore.SystemWebAdapters;" in text and "using System;" in text
    assert adapters.new_program(text, ["Cart"])[0] == text                              # once only
    assert adapters.new_program("var x = 1;", [])[1]                                    # nothing to hook into: a note


def test_old_side():
    g = adapters.old_global("using System.Web;\nnamespace A {\n    public class MvcApplication : HttpApplication {\n        protected void Application_Start()\n        {\n            RouteConfig.Register();\n        }\n    }\n}\n", ["Cart"])
    assert g.index("SystemWebAdapterConfiguration.AddSystemWebAdapters(this)") < g.index("RouteConfig.Register();")
    assert ".AddRemoteAppServer(" in g and ".AddSessionServer()" in g and ".AddAuthenticationServer()" in g and 'RegisterKey<string>("Cart")' in g
    assert "using System.Configuration;" in g and adapters.old_global("class X {}", []) is None
    w = adapters.old_web_config('<configuration>\n  <appSettings>\n  </appSettings>\n  <system.webServer>\n    <modules>\n    </modules>\n  </system.webServer>\n</configuration>')
    assert "SystemWebAdapterModule" in w and 'key="RemoteAppApiKey" value=""' in w
    assert adapters.old_web_config(w) == w
    bare = adapters.old_web_config("<configuration>\n</configuration>")
    assert "<modules>" in bare and "<appSettings>" in bare


def test_add_adapters_on_converted_solution(tmp_path):
    from migration_assistant import runner
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    state: dict = {}
    res = runner.apply_steps("t-ad", base, "", PROJECTS, ["sdk_style", "scaffold", "adapters"], [], None, state)
    assert [r["step"] for r in res] == ["sdk_style", "scaffold", "adapters"]
    changed = res[2]["changed"]
    assert "src.net10/Shop.Web/Program.cs" in changed and "Shop.Web/Global.asax.cs" in changed and "Shop.Web/Web.config" in changed
    new_proj = (base / net10.OUT_DIR / "Shop.Web/Shop.Web.csproj").read_text(encoding="utf-8")
    old_proj = (base / "Shop.Web/Shop.Web.csproj").read_text(encoding="utf-8")
    assert f'"{adapters.CORE_PACKAGE}" Version="{adapters.VERSION}"' in new_proj
    assert f'"{adapters.FRAMEWORK_PACKAGE}" Version="{adapters.VERSION}"' in old_proj and old_proj.count("<GeneratedBindingRedirectsAction>") == 1
    assert "RemoteAppApiKey" in (base / "Shop.Web/Web.config").read_text(encoding="utf-8")
    assert not any("packages.config" in n for n in res[2]["notes"])
    assert sorted(state["adapters"]["changed"]) == sorted(changed)
    again = runner.apply_steps("t-ad2", base, "", PROJECTS, ["adapters"], [], None, {})
    assert again[0]["changed"] == []                                                     # running it twice changes nothing


def test_classic_old_project_gets_a_note(tmp_path):
    base = tmp_path / "shop"
    shutil.copytree(FIXTURE, base)
    net10.scaffold(base, PROJECTS)
    changed, notes = adapters.add_adapters(base, PROJECTS)
    assert "src.net10/Shop.Web/Program.cs" in changed and "Shop.Web/Global.asax.cs" not in changed
    assert any("packages.config" in n and adapters.FRAMEWORK_PACKAGE in n for n in notes)


def test_sdk_style_web_leaves_compilers_to_the_sdk():
    proj = """<?xml version="1.0" encoding="utf-8"?>
<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">
  <PropertyGroup><ProjectTypeGuids>{349c5851-65df-11da-9384-00065b846f21};{fae04ec0-301f-11d3-bf4b-00c04f79efbc}</ProjectTypeGuids>
  <TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion><OutputType>Library</OutputType></PropertyGroup>
  <ItemGroup><Compile Include="Global.asax.cs" /></ItemGroup>
</Project>"""
    pc = ('<packages><package id="Microsoft.CodeDom.Providers.DotNetCompilerPlatform" version="2.0.1" />'
          '<package id="Microsoft.Net.Compilers" version="2.4.0" developmentDependency="true" /><package id="Microsoft.AspNet.Mvc" version="5.2.9" /></packages>')
    text, notes = convert.to_sdk_style(proj, "Web/Web.csproj", ["Global.asax.cs"], pc)
    assert "DotNetCompilerPlatform" not in text and "Microsoft.Net.Compilers" not in text and "Microsoft.AspNet.Mvc" in text
    assert "<GeneratedBindingRedirectsAction>Overwrite</GeneratedBindingRedirectsAction>" in text
    assert any("left to" in n for n in notes)
    cfg = 'type="Microsoft.CodeDom.Providers.DotNetCompilerPlatform.CSharpCodeProvider, Microsoft.CodeDom.Providers.DotNetCompilerPlatform, Version=2.0.1.0, Culture=neutral"'
    new, did = convert.codedom_config(cfg)
    assert did and "Version=3.6.0.0" in new and convert.codedom_config(new) == (new, False)
