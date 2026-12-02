"""Migration blockers, readiness score and effort band per project."""
from code_index import build_code_index
from migration import _score
from report import build_readiness_pdf

H = "headers"

FILES = [
    {"path": "Portal/Portal.csproj", "content": """<Project ToolsVersion="15.0"><PropertyGroup><TargetFrameworkVersion>v4.7.2</TargetFrameworkVersion><OutputType>Library</OutputType></PropertyGroup>
<ItemGroup><Reference Include="System.Web" /><Reference Include="Telerik.Web.UI, Version=2020.1" /></ItemGroup></Project>"""},
    {"path": "Portal/packages.config", "content": """<packages><package id="Microsoft.AspNet.Identity.Core" version="2.2.3" /><package id="Microsoft.Owin" version="4.2.2" />
<package id="Newtonsoft.Json" version="13.0.1" /><package id="Microsoft.CodeDom.Providers.DotNetCompilerPlatform" version="2.0.1" /></packages>"""},
    {"path": "Portal/Default.aspx", "content": '<%@ Page Language="C#" Inherits="Portal.Default" %>'},
    {"path": "Portal/Orders.aspx", "content": '<%@ Page Language="C#" Inherits="Portal.Orders" %>'},
    {"path": "Portal/Header.ascx", "content": '<%@ Control Language="C#" %>'},
    {"path": "Portal/Default.aspx.cs", "content": """using System.Web;
using System.Web.UI;
namespace Portal {
  public partial class Default : Page {
    protected void Page_Load(object s, System.EventArgs e) {
      var user = HttpContext.Current.User;
      Session["cart"] = new object();
      // var f = new BinaryFormatter();   commented out: not counted
    }
  }
}"""},
    {"path": "Portal/Cache.cs", "content": """using System.Runtime.Serialization.Formatters.Binary;
namespace Portal {
  public class Cache {
    public byte[] Save(object o) { var f = new BinaryFormatter(); return null; }
    public object Load(byte[] b) { return new BinaryFormatter().Deserialize(null); }
  }
}"""},
    {"path": "Portal/Plugins.cs", "content": """namespace Portal {
  public class Plugins : System.MarshalByRefObject {
    public void Load() { var d = System.AppDomain.CreateDomain("plugins"); System.AppDomain.Unload(d); var x = System.AppDomain.CurrentDomain; }
  }
}"""},
    {"path": "Services/Services.csproj", "content": "<Project ToolsVersion=\"15.0\"><PropertyGroup><TargetFrameworkVersion>v4.8</TargetFrameworkVersion></PropertyGroup></Project>"},
    {"path": "Services/Billing.svc", "content": '<%@ ServiceHost Service="Services.Billing" %>'},
    {"path": "Services/Billing.cs", "content": """using System.ServiceModel;
using System.Runtime.Remoting;
namespace Services {
  [ServiceContract] public interface IBilling { [OperationContract] void Pay(); }
  public class Billing : IBilling { public void Pay() { RemotingConfiguration.Configure("x.config", false); } }
}"""},
    {"path": "Tools/Tools.csproj", "content": "<Project ToolsVersion=\"15.0\"><PropertyGroup><TargetFrameworkVersion>v4.8</TargetFrameworkVersion><OutputType>Exe</OutputType></PropertyGroup></Project>"},
    {"path": "Tools/Program.cs", "content": "namespace Tools { static class Program { static void Main() { System.Console.WriteLine(System.Configuration.ConfigurationManager.AppSettings[\"x\"]); } } }"},
    {"path": "Api/Api.csproj", "content": '<Project Sdk="Microsoft.NET.Sdk.Web" />'},
    {"path": "Directory.Build.props", "content": "<Project><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>"},
    {"path": "Api/Program.cs", "content": "var app = WebApplication.Create(); app.Run();"},
]


def test_readiness_per_project():
    mig = build_code_index(FILES)["migration"]
    by = {p["name"]: p for p in mig["projects"]}
    portal = by["Portal"]
    ids = {f["id"]: f for f in portal["findings"]}
    assert portal["framework"] == "net472" and portal["kind"] == "Web Forms app"
    assert ids["webforms"]["severity"] == "blocker" and ids["webforms"]["count"] == 3     # 2 pages + 1 user control
    assert ids["httpcontext-current"]["count"] == 1 and ids["httpcontext-current"]["evidence"][0] == {"file": "Portal/Default.aspx.cs", "line": 6, "text": "var user = HttpContext.Current.User;"}
    assert ids["binaryformatter"]["count"] == 2                                             # the commented-out one is ignored
    assert ids["appdomain-create"]["count"] == 2 and ids["marshalbyref"]["count"] == 1      # CurrentDomain is fine
    pk = [f for f in portal["findings"] if f["id"] == "packages"]
    assert {f["severity"] for f in pk} == {"blocker", "high", "medium", "low"}
    blocker_pkgs = next(f for f in pk if f["severity"] == "blocker")
    assert "Telerik.Web.UI" in blocker_pkgs["title"] and "Newtonsoft" not in str(pk)
    assert "System.Web (assembly reference)" not in str(pk)                                # framework assemblies count through code use
    assert portal["findings"][0]["severity"] == "blocker"
    assert portal["band"]["id"] in ("significant", "rewrite") and portal["effort"]["size"] in ("M", "L", "XL")
    svc = by["Services"]
    assert svc["kind"] == "WCF service" and {f["id"] for f in svc["findings"]} >= {"wcf-host", "remoting"} and svc["blockers"] >= 2
    tools = by["Tools"]
    assert tools["kind"] == "Console app" and tools["band"]["id"] == "ready" and tools["effort"]["size"] == "S"
    api = by["Api"]
    assert api["framework"] == "net8.0" and api["band"]["id"] == "modern" and api["score"] == 100
    s = mig["summary"]
    assert s["legacy_projects"] == 3 and s["modern_projects"] == 1 and s["blockers"] >= 4
    assert s["effort"]["range"][0] < s["effort"]["days"] < s["effort"]["range"][1]
    assert dict(s["top_categories"])["System.Web"] == 1 and "score" in s["method"]
    pdf = build_readiness_pdf("Fixture", mig)
    assert pdf.startswith(b"%PDF") and len(pdf) > 2000


def test_score_is_capped_and_monotonic():
    one = _score([{"category": "BinaryFormatter", "severity": "high", "count": 1}])
    many = _score([{"category": "BinaryFormatter", "severity": "high", "count": 400}])
    assert one == 90 and 82 <= many < one
    worst = _score([{"category": c, "severity": "blocker", "count": 50} for c in ("System.Web", "WCF server", "Remoting", "Other Windows-only")])
    assert worst == 0


def test_migration_endpoints(client, maintainer, member, db):
    r = client.post("/api/ingest", json={"files": FILES}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = r.json()["projects"][0]["slug"]
    j = client.get(f"/api/projects/{slug}/code/migration", **{H: member[H]}).json()
    assert j["summary"]["legacy_projects"] == 3 and len(j["projects"]) == 4
    pdf = client.get(f"/api/projects/{slug}/code/migration.pdf", **{H: member[H]})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
