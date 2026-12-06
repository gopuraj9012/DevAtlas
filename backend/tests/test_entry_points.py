"""Entry-point inventory: every way in, and the auth that guards it."""
from code_index import build_code_index

H = "headers"

LEGACY = [
    {"path": "Shop/Shop.csproj", "content": "<Project ToolsVersion=\"15.0\"><PropertyGroup><TargetFrameworkVersion>v4.8</TargetFrameworkVersion></PropertyGroup></Project>"},
    {"path": "Shop/Web.config", "content": """<configuration>
  <system.web><authentication mode="Forms" /><authorization><deny users="?" /></authorization></system.web>
  <location path="Public"><system.web><authorization><allow users="*" /></authorization></system.web></location>
  <location path="Admin"><system.web><authorization><allow roles="Admins,Ops" /><deny users="*" /></authorization></system.web></location>
</configuration>"""},
    {"path": "Shop/Controllers/SecureController.cs", "content": """using System.Web.Mvc;
namespace Shop.Controllers {
  [Authorize]
  public abstract class SecureController : Controller { }
}"""},
    {"path": "Shop/Controllers/OrdersController.cs", "content": """using System.Web.Mvc;
namespace Shop.Controllers {
  [Authorize(Roles = "Sales,Admin")]
  public class OrdersController : SecureController {
    public ActionResult Index() { return View(); }
    [HttpPost]
    [ValidateAntiForgeryToken]
    public ActionResult Create(int id) { return RedirectToAction("Index"); }
    [HttpPost]
    public ActionResult Delete(int id) { return RedirectToAction("Index"); }
    [AllowAnonymous]
    public ActionResult Catalog() { return View(); }
  }
  public class ReportsController : SecureController {
    public ActionResult Daily() { return View(); }
  }
  public class HomeController : Controller {
    public ActionResult Index() { return View(); }
  }
}"""},
    {"path": "Shop/Controllers/Api/OrdersApiController.cs", "content": """using System.Web.Http;
namespace Shop.Controllers.Api {
  public class OrdersApiController : ApiController {
    public IHttpActionResult GetAll() { return Ok(); }
    [AdminOnly]
    public IHttpActionResult Post(int id) { return Ok(); }
  }
  public class AdminOnlyAttribute : AuthorizeAttribute { }
}"""},
    {"path": "Shop/Default.aspx", "content": '<%@ Page Language="C#" CodeBehind="Default.aspx.cs" Inherits="Shop.Default" %><asp:Button ID="Save" runat="server" OnClick="Save_Click" />'},
    {"path": "Shop/Default.aspx.cs", "content": """using System.Web.Services;
namespace Shop {
  public partial class Default : System.Web.UI.Page {
    protected void Page_Load(object sender, System.EventArgs e) { }
    protected void Save_Click(object sender, System.EventArgs e) { }
    [WebMethod] public static string Ping() { return "ok"; }
  }
}"""},
    {"path": "Shop/Public/About.aspx", "content": '<%@ Page Language="C#" Inherits="Shop.Public.About" %>'},
    {"path": "Shop/Public/About.aspx.cs", "content": "namespace Shop.Public { public partial class About : System.Web.UI.Page { protected void Page_Load(object s, System.EventArgs e) { } } }"},
    {"path": "Shop/Admin/Users.aspx", "content": '<%@ Page Language="C#" Inherits="Shop.Admin.Users" %>'},
    {"path": "Shop/Admin/Users.aspx.cs", "content": "namespace Shop.Admin { public partial class Users : System.Web.UI.Page { protected void Page_Load(object s, System.EventArgs e) { } } }"},
    {"path": "Shop/Services/Stock.asmx", "content": '<%@ WebService Language="C#" CodeBehind="Stock.asmx.cs" Class="Shop.Services.Stock" %>'},
    {"path": "Shop/Services/Stock.asmx.cs", "content": """using System.Web.Services;
namespace Shop.Services { public class Stock : WebService { [WebMethod] public int Count(string sku) { return 1; } public void Helper() { } } }"""},
    {"path": "Shop/Export.ashx", "content": '<%@ WebHandler Language="C#" Class="Shop.Export" %>'},
    {"path": "Shop/Export.ashx.cs", "content": "namespace Shop { public class Export : System.Web.IHttpHandler { public void ProcessRequest(System.Web.HttpContext c) { } public bool IsReusable => false; } }"},
    {"path": "Shop/Wcf/IBilling.cs", "content": """using System.ServiceModel;
namespace Shop.Wcf {
  [ServiceContract] public interface IBilling { [OperationContract] decimal Quote(int id); [OperationContract] void Refund(int id); }
}"""},
    {"path": "Shop/Wcf/Billing.svc.cs", "content": """using System.Security.Permissions;
namespace Shop.Wcf {
  public class Billing : IBilling {
    public decimal Quote(int id) { return 1; }
    [PrincipalPermission(SecurityAction.Demand, Role = "Finance")] public void Refund(int id) { }
  }
}"""},
    {"path": "Shop/Wcf/Billing.svc", "content": '<%@ ServiceHost Language="C#" Service="Shop.Wcf.Billing" CodeBehind="Billing.svc.cs" %>'},
    {"path": "Shop/Global.asax.cs", "content": "namespace Shop { public class MvcApplication : System.Web.HttpApplication { protected void Application_Start() { } } }"},
    {"path": "Worker/Worker.csproj", "content": "<Project ToolsVersion=\"15.0\" />"},
    {"path": "Worker/QueueService.cs", "content": """namespace Worker {
  public class QueueService : System.ServiceProcess.ServiceBase { protected override void OnStart(string[] args) { } }
  static class Program { static void Main() { } }
}"""},
]

MODERN = [
    {"path": "Api/Api.csproj", "content": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>'},
    {"path": "Api/Program.cs", "content": """var builder = WebApplication.CreateBuilder(args);
builder.Services.AddRazorPages(options =>
{
    options.Conventions.AuthorizeFolder("/Admin", "AdminPolicy");
    options.Conventions.AllowAnonymousToPage("/Admin/Login");
});
builder.Services.AddHostedService<Cleanup>();
var app = builder.Build();
var api = app.MapGroup("/api/orders").RequireAuthorization("OrdersPolicy");
api.MapGet("/", (IOrders o) => o.All());
api.MapPost("/{id}", OrderHandlers.Create);
var open = app.MapGroup("/public");
open.MapGet("/ping", () => "pong");   // MapGet("/commented") is ignored
app.MapDelete("/admin/cache", () => Results.Ok()).RequireAuthorization(p => p.RequireRole("Ops"));
app.MapGet("/status", [AllowAnonymous] () => "ok");
app.MapHealthChecks("/health");
app.MapHub<ChatHub>("/hubs/chat");
app.MapGrpcService<GreeterService>();
app.MapRazorPages();
RecurringJob.AddOrUpdate<Reports>("nightly-report", r => r.Run(), Cron.Daily());
BackgroundJob.Enqueue<Mailer>(m => m.Send());
app.Run();
"""},
    {"path": "Api/OrderHandlers.cs", "content": "public static class OrderHandlers { public static IResult Create(int id) => Results.Ok(); }"},
    {"path": "Api/ChatHub.cs", "content": """using Microsoft.AspNetCore.Authorization; using Microsoft.AspNetCore.SignalR;
[Authorize] public class ChatHub : Hub { public Task Send(string m) => Task.CompletedTask; public override Task OnConnectedAsync() => base.OnConnectedAsync(); }"""},
    {"path": "Api/GreeterService.cs", "content": "public class GreeterService : Greeter.GreeterBase { public override Task<HelloReply> SayHello(HelloRequest r, ServerCallContext c) => null; }"},
    {"path": "Api/Cleanup.cs", "content": "public class Cleanup : BackgroundService { protected override Task ExecuteAsync(CancellationToken t) => Task.CompletedTask; }"},
    {"path": "Api/Controllers/ProductsController.cs", "content": """using Microsoft.AspNetCore.Mvc;
[ApiController]
[Route("api/[controller]")]
public class ProductsController : ControllerBase {
    [HttpGet] public IActionResult List() => Ok();
    [HttpPost, Authorize(Policy = "Editors")] public IActionResult Add() => Ok();
}"""},
    {"path": "Api/Pages/Admin/Index.cshtml", "content": "@page\n@model Api.Pages.Admin.IndexModel\n<h1>Admin</h1>"},
    {"path": "Api/Pages/Admin/Index.cshtml.cs", "content": "namespace Api.Pages.Admin { public class IndexModel : PageModel { public void OnGet() { } public void OnPostPurge() { } } }"},
    {"path": "Api/Pages/Admin/Login.cshtml", "content": "@page\n@model Api.Pages.Admin.LoginModel"},
    {"path": "Api/Pages/Admin/Login.cshtml.cs", "content": "namespace Api.Pages.Admin { public class LoginModel : PageModel { public void OnGet() { } } }"},
    {"path": "Api/Components/Pages/Counter.razor", "content": "﻿@page \"/counter\"\n@page \"/count\"\n@attribute [Authorize(Roles = \"Staff\")]\n<p>count</p>"},
    {"path": "Func/Functions.cs", "content": """public class Functions {
    [FunctionName("GetOrder")]
    public IActionResult Run([HttpTrigger(AuthorizationLevel.Function, "get", Route = "orders/{id}")] HttpRequest req) => null;
    [FunctionName("Nightly")]
    public void Nightly([TimerTrigger("0 0 2 * * *")] TimerInfo t) { }
    [FunctionName("Public")]
    public IActionResult Open([HttpTrigger(AuthorizationLevel.Anonymous, "post")] HttpRequest req) => null;
}"""},
]


def _inv(files):
    code = build_code_index(files)
    return code, {(e["kind"], e["label"]): e for e in code["entries"]}


def test_legacy_entry_points_and_auth():
    code, by = _inv(LEGACY)
    s = code["entry_summary"]
    # MVC: class roles, inherited [Authorize] from the base controller, method-level AllowAnonymous, CSRF on posts
    idx = by[("mvc_action", "OrdersController.Index")]
    assert idx["auth"]["status"] == "roles" and idx["auth"]["roles"] == ["Admin", "Sales"] and idx["routes"][0] == "/Orders/Index/{id?}"
    assert by[("mvc_action", "OrdersController.Catalog")]["auth"]["status"] == "anonymous"
    daily = by[("mvc_action", "ReportsController.Daily")]["auth"]
    assert daily["status"] == "authenticated" and daily["source"] == "base class SecureController"
    assert by[("mvc_action", "OrdersController.Create")]["csrf"] is True and by[("mvc_action", "OrdersController.Delete")]["csrf"] is False
    assert by[("mvc_action", "HomeController.Index")]["auth"]["status"] == "open"
    # Web API: convention verbs and a custom [AdminOnly] : AuthorizeAttribute
    assert by[("webapi_action", "OrdersApiController.GetAll")]["verbs"] == ["GET"]
    assert by[("webapi_action", "OrdersApiController.Post")]["auth"]["status"] == "custom"
    # Web Forms: web.config rules, most specific <location> wins
    page = by[("webforms_page", "Default.aspx")]
    assert page["routes"] == ["/Default.aspx"] and page["auth"]["status"] == "authenticated" and page["auth"]["source"] == "web.config"
    assert page["handler"] == "Shop.Default.Page_Load(object,EventArgs)"
    assert by[("webforms_page", "About.aspx")]["auth"]["status"] == "anonymous"
    users = by[("webforms_page", "Users.aspx")]["auth"]
    assert users["status"] == "roles" and users["roles"] == ["Admins", "Ops"]
    assert by[("page_method", "Default.aspx Ping")]["routes"] == ["/Default.aspx/Ping"]
    stock = [e for e in code["entries"] if e["kind"] == "asmx_operation"]
    assert [e["label"] for e in stock] == ["Stock.Count"] and stock[0]["routes"] == ["/Services/Stock.asmx/Count"]
    assert by[("http_handler", "Export.ashx")]["handler"].startswith("Shop.Export.ProcessRequest")
    # WCF: operations from the contract, auth from the implementation, route from the .svc
    refund = by[("wcf_operation", "IBilling.Refund")]
    assert refund["auth"]["status"] == "roles" and refund["auth"]["roles"] == ["Finance"] and refund["routes"] == ["/Wcf/Billing.svc/Refund"]
    assert by[("wcf_operation", "IBilling.Quote")]["auth"]["status"] == "open"
    # background and startup
    assert by[("windows_service", "QueueService")]["project"] == "Worker"
    assert ("program_main", "Program.Main") in by and ("global_asax", "MvcApplication.Application_Start") in by
    assert "web.config authentication mode: Forms" in s["notes"]
    assert s["open_network"] == sum(1 for e in code["entries"] if e["group"] in ("web_ui", "http_api", "service") and e["auth"]["status"] == "open")


def test_global_filter_protects_mvc():
    files = LEGACY + [{"path": "Shop/App_Start/FilterConfig.cs", "content": """namespace Shop {
  public class FilterConfig { public static void RegisterGlobalFilters(GlobalFilterCollection filters) { filters.Add(new AuthorizeAttribute()); } } }"""}]
    _, by = _inv(files)
    home = by[("mvc_action", "HomeController.Index")]["auth"]
    assert home["status"] == "authenticated" and home["source"].startswith("global filter (FilterConfig.cs")


def test_modern_entry_points_and_auth():
    code, by = _inv(MODERN)
    mins = {e["routes"][0]: e for e in code["entries"] if e["kind"] == "minimal_api"}
    assert set(mins) == {"/api/orders/", "/api/orders/{id}", "/public/ping", "/admin/cache", "/status"}   # the commented-out map is not listed
    assert mins["/api/orders/"]["auth"]["policies"] == ["OrdersPolicy"]
    assert mins["/api/orders/{id}"]["handler"] == "OrderHandlers.Create(int)" and mins["/api/orders/{id}"]["verbs"] == ["POST"]
    assert mins["/public/ping"]["auth"]["status"] == "open"
    assert mins["/admin/cache"]["auth"] == {**mins["/admin/cache"]["auth"], "status": "roles", "roles": ["Ops"]}
    assert mins["/status"]["auth"]["status"] == "anonymous"
    assert by[("health_check", "Health check /health")]["routes"] == ["/health"]
    send = by[("signalr_hub", "ChatHub.Send")]
    assert send["routes"] == ["/hubs/chat"] and send["auth"]["status"] == "authenticated" and ("signalr_hub", "ChatHub.OnConnectedAsync") not in by
    assert ("grpc_service", "GreeterService.SayHello") in by
    add = by[("webapi_action", "ProductsController.Add")]
    assert add["routes"] == ["/api/Products"] and add["auth"]["policies"] == ["Editors"] and add.get("csrf") is None
    # Razor Pages conventions: folder policy, anonymous page override
    purge = by[("razor_page", "Index.cshtml OnPostPurge")]
    assert purge["routes"] == ["/Admin?handler=Purge"] and purge["auth"]["policies"] == ["AdminPolicy"]
    assert by[("razor_page", "Login.cshtml OnGet")]["auth"]["status"] == "anonymous"
    counter = by[("blazor_page", "Counter.razor")]
    assert counter["routes"] == ["/counter", "/count"] and counter["auth"]["roles"] == ["Staff"]
    # background work and functions
    assert by[("background_service", "Cleanup")]["handler"].startswith("Cleanup.ExecuteAsync")
    nightly = by[("hangfire_job", "nightly-report")]
    assert nightly["schedule"] == "Cron.Daily()" and nightly["type"] is None
    assert ("hangfire_job", "Enqueue Mailer") in by
    get_order = by[("azure_function", "GetOrder")]
    assert get_order["routes"] == ["/api/orders/{id}"] and get_order["verbs"] == ["GET"] and get_order["auth"]["status"] == "key"
    assert by[("azure_function", "Public")]["auth"]["status"] == "anonymous"
    assert by[("azure_function", "Nightly")]["schedule"] == "0 0 2 * * *" and by[("azure_function", "Nightly")]["trigger"] == "Timer"
    assert ("program_main", "Program.cs (top-level statements)") in by


def test_entries_are_saved_and_served(client, maintainer, member, db):
    files = [f for f in MODERN if f["path"].startswith("Api/")]
    r = client.post("/api/ingest", json={"files": files}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = r.json()["projects"][0]["slug"]
    j = client.get(f"/api/projects/{slug}/code/entries", **{H: member[H]}).json()
    assert j["summary"]["total"] == len(j["entries"]) > 10
    assert j["labels"]["groups"]["http_api"] == "HTTP APIs"
    assert any(e["kind"] == "minimal_api" and e["routes"] == ["/status"] for e in j["entries"])
    for coll in ("code_types", "code_views", "code_meta", "code_entries"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": ["Api"]}})


def test_http_application_is_not_a_handler():
    files = [{"path": "W/W.csproj", "content": "<Project ToolsVersion=\"15.0\" />"},
             {"path": "W/Global.asax.cs", "content": "public class MvcApplication : System.Web.HttpApplication { protected void Application_Start() { } }"}]
    code = build_code_index(files)
    types = {t["name"]: t for t in code["types"]}
    types["MvcApplication"]["all_bases"] = ["HttpApplication", "IHttpHandler", "IHttpAsyncHandler"]   # what Roslyn reports
    from entry_points import build_inventory
    inv = build_inventory(code["types"], code["views"], files)
    assert not any(e["kind"] == "http_handler" for e in inv["entries"])
    assert any(e["kind"] == "global_asax" for e in inv["entries"])
