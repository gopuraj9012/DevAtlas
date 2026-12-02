"""Readiness rules for old code: .NET 2.0/3.5 (CLR 2), 4.0-4.6.1, LINQ to SQL, OracleClient, WSE, ASMX clients,
Enterprise Library, ASP.NET AJAX, Thread.Abort, typed DataSets, and classic ASP dynamic navigation / missing includes."""
from code_index import build_code_index

OLD = '<Project ToolsVersion="3.5" DefaultTargets="Build" xmlns="http://schemas.microsoft.com/developer/msbuild/2003">'
FILES = [
    # VS 2005: no TargetFrameworkVersion at all -> .NET 2.0
    {"path": "Legacy2005/Legacy2005.csproj", "content": OLD + "<PropertyGroup><OutputType>Library</OutputType></PropertyGroup></Project>"},
    {"path": "Legacy2005/Billing.cs", "content": """using System.Data.OracleClient;
using Microsoft.Web.Services3;
namespace Legacy2005 {
  public class Billing {
    public void Run() { var c = new OracleConnection("x"); System.Threading.Thread.CurrentThread.Abort(); }
  }
  public class RatesProxy : System.Web.Services.Protocols.SoapHttpClientProtocol { }
}"""},
    # .NET 3.5 web app with LINQ to SQL and ASP.NET AJAX
    {"path": "Portal35/Portal35.csproj", "content": OLD + "<PropertyGroup><TargetFrameworkVersion>v3.5</TargetFrameworkVersion></PropertyGroup></Project>"},
    {"path": "Portal35/Shop.dbml", "content": '<Database Name="Shop"><Table Name="dbo.Orders" Member="Orders"/><Table Name="dbo.Customers" Member="Customers"/></Database>'},
    {"path": "Portal35/Shop.designer.cs", "content": """using System.Data.Linq;
namespace Portal35 { public partial class ShopDataContext : System.Data.Linq.DataContext { public ShopDataContext() : base("x") { } } }"""},
    {"path": "Portal35/Orders.aspx", "content": '<%@ Page Language="C#" Inherits="Portal35.Orders" %><asp:ScriptManager runat="server"/><asp:UpdatePanel runat="server"></asp:UpdatePanel>'},
    {"path": "Portal35/Orders.aspx.cs", "content": """using Microsoft.Practices.EnterpriseLibrary.Data;
namespace Portal35 { public partial class Orders : System.Web.UI.Page { protected void Page_Load(object s, System.EventArgs e) { } } }"""},
    {"path": "Portal35/Reports.xsd.cs", "content": "namespace Portal35 { public partial class ReportsDataSet : global::System.Data.DataSet { } }"},
    # 4.0: out of support, small finding only
    {"path": "Tools40/Tools40.csproj", "content": OLD + "<PropertyGroup><TargetFrameworkVersion>v4.0</TargetFrameworkVersion><OutputType>Exe</OutputType></PropertyGroup></Project>"},
    {"path": "Tools40/Program.cs", "content": "namespace Tools40 { static class Program { static void Main() { var t = new System.Net.WebClient(); } } }"},
    # classic ASP with a computed transfer and an include that is not in the import
    {"path": "Site/default.asp", "content": """<!-- #include virtual="/shared/header.inc" -->
<% Dim target : target = Request("p") & ".asp"
Server.Transfer target %>"""},
]


def _findings(code, name):
    p = next(p for p in code["migration"]["projects"] if p["name"] == name)
    return p, {f["id"]: f for f in p["findings"]}


def test_old_framework_rules():
    code = build_code_index(FILES)
    p, f = _findings(code, "Legacy2005")
    assert p["framework"] == "net20"
    assert f["clr2"]["severity"] == "high" and "assumed" in f["clr2"]["title"] and "4.8 first" in f["clr2"]["todo"]
    assert f["oracle-client"]["count"] == 2 and f["wse"]["severity"] == "blocker" and f["asmx-client"]["count"] == 1
    assert f["thread-abort"]["count"] == 1
    p, f = _findings(code, "Portal35")
    assert p["framework"] == "net35" and f["clr2"]["title"] == ".NET Framework 3.5 (CLR 2)"
    l2s = f["linq-to-sql"]
    assert l2s["severity"] == "high" and any("2 tables: dbo.Orders, dbo.Customers" in e["text"] for e in l2s["evidence"])
    assert f["aspnet-ajax"]["count"] == 1 and f["enterprise-library"]["count"] == 1 and f["typed-dataset"]["count"] == 1
    assert f["webforms"]["severity"] == "blocker"
    p, f = _findings(code, "Tools40")
    assert f["old-4x"]["severity"] == "low" and "clr2" not in f and p["band"]["id"] == "ready"


def test_classic_asp_dynamic_and_missing_includes():
    code = build_code_index(FILES)
    p = next(p for p in code["migration"]["projects"] if p["kind"] == "Classic ASP site")
    f = {x["id"]: x for x in p["findings"]}
    assert f["asp-dynamic-nav"]["evidence"][0]["text"] == "Server.Transfer target"
    assert f["asp-missing-includes"]["evidence"][0]["text"] == "/shared/header.inc"
