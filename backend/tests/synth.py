"""A synthetic .NET Framework solution of any size, for the large-solution checks (phase 6.6).

`solution(projects, per_project)` returns DevAtlas file dicts ({path, content}): MVC 5 web projects with controllers,
views, services, repositories (ADO.NET with stored procedures) and models, and class libraries they reference, plus a
.sln, web.config and packages.config per project. `write(files, root)` puts them on disk for the runner steps.
"""
from __future__ import annotations

from pathlib import Path

OLD = ('<?xml version="1.0" encoding="utf-8"?>\n<Project ToolsVersion="15.0" DefaultTargets="Build" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">\n'
       '  <PropertyGroup>\n    <OutputType>Library</OutputType>\n    <RootNamespace>{ns}</RootNamespace>\n    <AssemblyName>{ns}</AssemblyName>\n'
       '    <TargetFrameworkVersion>v4.8</TargetFrameworkVersion>\n  </PropertyGroup>\n  <ItemGroup>\n{compile}  </ItemGroup>\n{refs}</Project>\n')


def _controller(ns: str, i: int) -> str:
    return f"""using System.Web.Mvc;
using {ns}.Services;

namespace {ns}.Controllers
{{
    [Authorize]
    public class Thing{i}Controller : Controller
    {{
        private readonly Thing{i}Service _service = new Thing{i}Service();

        public ActionResult Index()
        {{
            ViewBag.Count = _service.Count();
            return View(_service.All());
        }}

        [HttpPost]
        [ValidateAntiForgeryToken]
        public ActionResult Save(int id, string name)
        {{
            _service.Save(id, name);
            Session["last{i}"] = id;
            return RedirectToAction("Index");
        }}
    }}
}}
"""


def _service(ns: str, i: int) -> str:
    return f"""using System.Collections.Generic;
using System.Data;
using System.Data.SqlClient;
using {ns}.Models;

namespace {ns}.Services
{{
    public class Thing{i}Service
    {{
        private readonly string _cs = System.Configuration.ConfigurationManager.ConnectionStrings["Main"].ConnectionString;

        public int Count()
        {{
            using (var con = new SqlConnection(_cs))
            using (var cmd = new SqlCommand("dbo.usp_Thing{i}_Count", con) {{ CommandType = CommandType.StoredProcedure }})
            {{
                con.Open();
                return (int)cmd.ExecuteScalar();
            }}
        }}

        public List<Thing{i}> All()
        {{
            var list = new List<Thing{i}>();
            using (var con = new SqlConnection(_cs))
            using (var cmd = new SqlCommand("SELECT Id, Name FROM dbo.Thing{i}", con))
            {{
                con.Open();
                using (var r = cmd.ExecuteReader())
                    while (r.Read()) list.Add(new Thing{i} {{ Id = r.GetInt32(0), Name = r.GetString(1) }});
            }}
            return list;
        }}

        public void Save(int id, string name)
        {{
            using (var con = new SqlConnection(_cs))
            using (var cmd = new SqlCommand("dbo.usp_Thing{i}_Save", con) {{ CommandType = CommandType.StoredProcedure }})
            {{
                cmd.Parameters.AddWithValue("@id", id);
                cmd.Parameters.AddWithValue("@name", name);
                con.Open();
                cmd.ExecuteNonQuery();
            }}
        }}
    }}
}}
"""


def _model(ns: str, i: int) -> str:
    return f"namespace {ns}.Models\n{{\n    public class Thing{i}\n    {{\n        public int Id {{ get; set; }}\n        public string Name {{ get; set; }}\n    }}\n}}\n"


def _view(ns: str, i: int) -> str:
    return (f"@model System.Collections.Generic.List<{ns}.Models.Thing{i}>\n<h2>Thing {i}</h2>\n"
            f"@using (Html.BeginForm(\"Save\", \"Thing{i}\")) {{ @Html.AntiForgeryToken() <input name=\"name\" /> <button>Save</button> }}\n"
            f"<ul>@foreach (var t in Model) {{ <li>@Html.ActionLink(t.Name, \"Index\", \"Thing{i}\")</li> }}</ul>\n")


def solution(projects: int = 40, per_project: int = 32) -> list[dict]:
    """About projects * (per_project * 4 + 5) files: per_project controllers, services, models and views per web project."""
    files, sln = [], []
    for p in range(projects):
        web = p % 2 == 0
        name = f"App{p:02d}.{'Web' if web else 'Core'}"
        d = name
        compile_items = []
        for i in range(per_project):
            n = p * 1000 + i
            if web:
                files.append({"path": f"{d}/Controllers/Thing{n}Controller.cs", "content": _controller(name, n)})
                files.append({"path": f"{d}/Views/Thing{n}/Index.cshtml", "content": _view(name, n)})
                compile_items.append(f'    <Compile Include="Controllers\\Thing{n}Controller.cs" />\n')
            files.append({"path": f"{d}/Services/Thing{n}Service.cs", "content": _service(name, n)})
            files.append({"path": f"{d}/Models/Thing{n}.cs", "content": _model(name, n)})
            compile_items += [f'    <Compile Include="Services\\Thing{n}Service.cs" />\n', f'    <Compile Include="Models\\Thing{n}.cs" />\n']
        refs = f'  <ItemGroup>\n    <ProjectReference Include="..\\App{p + 1:02d}.Core\\App{p + 1:02d}.Core.csproj" />\n  </ItemGroup>\n' if web else ""
        files.append({"path": f"{d}/{name}.csproj", "content": OLD.format(ns=name, compile="".join(compile_items), refs=refs)})
        files.append({"path": f"{d}/packages.config", "content": '<?xml version="1.0" encoding="utf-8"?>\n<packages>\n  <package id="Microsoft.AspNet.Mvc" version="5.2.9" targetFramework="net48" />\n'
                                                               '  <package id="Newtonsoft.Json" version="13.0.3" targetFramework="net48" />\n</packages>\n'})
        files.append({"path": f"{d}/{'Web' if web else 'App'}.config", "content": '<?xml version="1.0"?>\n<configuration>\n  <connectionStrings>\n'
                      '    <add name="Main" connectionString="Data Source=.;Initial Catalog=Shop;Integrated Security=True" />\n  </connectionStrings>\n'
                      '  <system.web>\n    <compilation targetFramework="4.8" />\n    <authentication mode="Forms" />\n  </system.web>\n</configuration>\n'})
        if web:
            files.append({"path": f"{d}/Global.asax.cs", "content": f"using System.Web.Mvc;\nusing System.Web.Routing;\nnamespace {name}\n{{\n    public class MvcApplication : System.Web.HttpApplication\n"
                          "    {\n        protected void Application_Start()\n        {\n            AreaRegistration.RegisterAllAreas();\n"
                          "            RouteTable.Routes.MapRoute(\"Default\", \"{controller}/{action}/{id}\", new { controller = \"Home\", action = \"Index\", id = UrlParameter.Optional });\n"
                          "        }\n    }\n}\n"})
        sln.append(f'Project("{{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}}") = "{name}", "{d}\\{name}.csproj", "{{00000000-0000-0000-0000-{p:012d}}}"\nEndProject\n')
    files.append({"path": "Big.sln", "content": "Microsoft Visual Studio Solution File, Format Version 12.00\n" + "".join(sln)})
    return files


def write(files: list[dict], root: Path) -> Path:
    for f in files:
        p = root / f["path"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f["content"], encoding="utf-8")
    return root
