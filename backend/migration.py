"""Migration blockers and readiness: per project, what stands between it and .NET 10, a 0-100 score and an effort band.

Read from the code at import: project files (target framework, SDK style, packages.config / PackageReference, assembly
references), C# source (usings and API use), and Web Forms markup. Every finding carries its evidence (file and line) and
what to do on .NET 10.

The score and effort are deliberately simple and shown with their rules, so they can be explained in a meeting:
  score  = 100 minus a penalty per blocker category (capped per category), never below 0
  effort = a base for the project's size plus days per finding (pages, contracts, call sites...), shown as a range
They are rough planning numbers, not quotes.
"""
from __future__ import annotations

import math
import posixpath
import re
from collections import defaultdict

SEVERITY_ORDER = {"blocker": 0, "high": 1, "medium": 2, "low": 3}
# penalty for the first occurrence, extra per doubling of occurrences, and the cap for one category
PENALTY = {"blocker": (22, 4, 34), "high": (10, 3, 18), "medium": (5, 2, 9), "low": (1.5, 0.5, 3)}
BANDS = [(85, "ready", "Ready", "Mostly project-file and package updates"),
         (65, "moderate", "Moderate", "Some rework in a few areas"),
         (40, "significant", "Significant", "Substantial rework; plan it as a project"),
         (0, "rewrite", "Rewrite-level", "Large parts need rebuilding on new technology")]
EFFORT_BANDS = [(10, "S", "up to 2 weeks"), (30, "M", "2 to 6 weeks"), (65, "L", "6 to 13 weeks"), (10**9, "XL", "more than 3 months")]

# (id, category, title, severity, regex over C# source, days per occurrence, cap days, what to do)
SOURCE_RULES = [
    ("httpcontext-current", "System.Web", "HttpContext.Current", "high", r"\bHttpContext\s*\.\s*Current\b", 0.15, 15,
     "Inject IHttpContextAccessor (or pass HttpContext) instead of the static HttpContext.Current."),
    ("session-state", "System.Web", "Session state", "medium", r"\b(?:HttpContext\.Current\.)?Session\s*\[\s*\"", 0.1, 8,
     "ASP.NET Core session stores bytes/strings only; move objects to a typed session wrapper or a cache."),
    ("system-web-other", "System.Web", "Other System.Web APIs (Request, Response, Server, Cache)", "medium",
     r"\b(?:HttpRuntime\.Cache|Server\.MapPath|HttpRuntime\.AppDomainAppPath|Request\.ServerVariables|Response\.Redirect|FormsAuthentication\.)", 0.1, 8,
     "Replace with ASP.NET Core equivalents (IMemoryCache, IWebHostEnvironment, cookie authentication, Redirect results)."),
    ("http-module", "System.Web", "HTTP modules and handlers", "medium", r"\b(?:IHttpModule|IHttpHandler|IHttpAsyncHandler|HttpTaskAsyncHandler)\b", 1.0, 10,
     "Rewrite as ASP.NET Core middleware or endpoints."),
    ("global-asax", "System.Web", "Global.asax application events", "low", r"\bclass\s+\w+\s*:\s*(?:System\.Web\.)?HttpApplication\b", 1.0, 2,
     "Move start-up code to Program.cs and request events to middleware."),
    ("owin", "System.Web", "OWIN / Katana start-up", "medium", r"\busing\s+Owin\s*;|\bIAppBuilder\b", 1.5, 6,
     "Replace OWIN middleware and IAppBuilder start-up with the ASP.NET Core pipeline."),
    ("wcf-host", "WCF server", "WCF service hosting", "blocker", r"\bnew\s+ServiceHost\s*\(|\bServiceHostFactory\b|\bServiceHostBase\b", 2.0, 10,
     "Host the contracts with CoreWCF, or expose them as gRPC or REST endpoints."),
    ("wcf-client", "WCF client", "WCF client proxies", "low", r"\b(?:ClientBase<|ChannelFactory<)", 0.25, 4,
     "WCF clients run on .NET 10 with the System.ServiceModel.* packages; regenerate proxies with dotnet-svcutil."),
    ("remoting", "Remoting", ".NET Remoting", "blocker", r"\bSystem\.Runtime\.Remoting\b|\bRemotingConfiguration\b|\bRemotingServices\b|\bChannelServices\b", 3.0, 25,
     "Remoting is gone in .NET Core and later; replace with gRPC, REST or a message queue."),
    ("marshalbyref", "Remoting", "MarshalByRefObject types", "high", r":\s*(?:System\.)?MarshalByRefObject\b", 0.5, 8,
     "Usually tied to Remoting or AppDomains; remove the base class once the cross-domain call is gone."),
    ("appdomain-create", "AppDomain", "Creating or unloading AppDomains", "high", r"\bAppDomain\s*\.\s*(?:CreateDomain|Unload)\b|\bnew\s+AppDomainSetup\b|\.CreateInstanceAndUnwrap\s*\(",
     2.0, 12, ".NET Core has one AppDomain; use AssemblyLoadContext for isolation or a separate process."),
    ("binaryformatter", "BinaryFormatter", "BinaryFormatter and other unsafe formatters", "high",
     r"\b(?:BinaryFormatter|NetDataContractSerializer|SoapFormatter|LosFormatter|ObjectStateFormatter)\b", 1.0, 15,
     "Removed from the runtime in .NET 9, so it is not available on .NET 10; switch to System.Text.Json, DataContractSerializer or protobuf."),
    ("com-plus", "Other Windows-only", "COM+ / Enterprise Services", "blocker", r"\bSystem\.EnterpriseServices\b|:\s*ServicedComponent\b", 3.0, 15,
     "No support on .NET Core; move the transactional component into a normal service."),
    ("workflow", "Other Windows-only", "Windows Workflow Foundation", "blocker", r"\bSystem\.Activities\b|\bSystem\.Workflow\b", 5.0, 30,
     "WF is not on .NET Core; use CoreWF or rewrite the workflow as code or a workflow engine."),
    ("cas", "Other Windows-only", "Code Access Security", "low", r"\bPrincipalPermission\b|\bSecurityPermission\b|\bSecurityAction\.(?:Demand|Assert)\b", 0.1, 3,
     "CAS is not enforced on .NET Core; use ASP.NET Core authorization policies."),
    ("ef6", "Data access", "Entity Framework 6", "medium", r"\busing\s+System\.Data\.Entity\b", 0.3, 10,
     "EF 6.4+ runs on .NET 10 as a stop-gap; plan the move to EF Core (different APIs for configuration and queries)."),
    ("configurationmanager", "Configuration", "ConfigurationManager / web.config settings", "low", r"\bConfigurationManager\s*\.\s*(?:AppSettings|ConnectionStrings)\b", 0.05, 3,
     "Move settings to appsettings.json and IConfiguration/IOptions (or keep System.Configuration.ConfigurationManager short-term)."),
    ("registry", "Other Windows-only", "Windows registry", "low", r"\bMicrosoft\.Win32\.Registry\b|\bRegistry\s*\.\s*(?:LocalMachine|CurrentUser)\b", 0.25, 3,
     "Works on Windows only; move settings to configuration if the app should run on Linux or containers."),
    ("linq-to-sql", "Data access", "LINQ to SQL", "high", r"\busing\s+System\.Data\.Linq\b|:\s*(?:System\.Data\.Linq\.)?DataContext\b", 1.0, 15,
     "LINQ to SQL has no .NET 10 version; scaffold an EF Core model from the same database (most LINQ queries carry over) or move hot paths to Dapper."),
    ("oracle-client", "Data access", "System.Data.OracleClient", "high", r"\busing\s+System\.Data\.OracleClient\b|\bOracleConnection\b", 0.5, 6,
     "Removed from .NET; switch to Oracle.ManagedDataAccess.Core (same ADO.NET shape)."),
    ("wse", "WCF server", "Web Services Enhancements (WSE 2/3)", "blocker", r"\bMicrosoft\.Web\.Services[23]\b", 2.0, 10,
     "WSE has been retired since .NET 3.5; move the WS-Security endpoints to CoreWCF, or put a gateway in front and expose REST."),
    ("asmx-client", "WCF client", "ASMX web references (SoapHttpClientProtocol)", "medium", r"\bSoapHttpClientProtocol\b", 0.5, 6,
     "Regenerate the client with dotnet-svcutil (or call the service with HttpClient once it is migrated)."),
    ("enterprise-library", "Framework-only packages", "Enterprise Library blocks in code", "high", r"\busing\s+Microsoft\.Practices\.EnterpriseLibrary\b", 0.5, 10,
     "Replace each block: Data with Dapper or EF Core, Logging with ILogger, Caching with IMemoryCache, Validation with DataAnnotations or FluentValidation."),
    ("thread-abort", "Runtime behaviour", "Thread.Abort / Suspend / Resume", "medium", r"\b(?:Thread\.CurrentThread|\w*[Tt]hread\w*)\s*\.\s*(?:Abort|Suspend|Resume)\s*\(\s*\)", 0.5, 5,
     "These throw PlatformNotSupportedException on .NET 10; use CancellationToken and cooperative shutdown."),
    ("typed-dataset", "Data access", "Typed DataSets", "low", r":\s*(?:global::)?System\.Data\.(?:TypedTableBase<|DataSet\b)", 0.2, 4,
     "Typed DataSets run on .NET 10, but the designer is Windows Forms-only; plan to replace them with plain classes over time."),
]
OLD_FRAMEWORKS = {"net20": "2.0", "net30": "3.0", "net35": "3.5", "net40": "4.0", "net45": "4.5", "net451": "4.5.1", "net452": "4.5.2", "net46": "4.6", "net461": "4.6.1"}

# NuGet packages and assembly references that only work on .NET Framework (name regex, severity, days, what to do)
PACKAGE_RULES = [
    (r"^Microsoft\.AspNet\.Mvc$|^System\.Web\.Mvc$", "medium", 0.5, "ASP.NET Core MVC is part of the framework; remove the package and port controllers."),
    (r"^Microsoft\.AspNet\.WebApi|^System\.Web\.Http", "medium", 0.5, "ASP.NET Core includes Web API; remove the package and port controllers."),
    (r"^Microsoft\.AspNet\.WebPages|^Microsoft\.AspNet\.Razor$|^System\.Web\.WebPages|^System\.Web\.Razor", "low", 0.25, "Razor is built into ASP.NET Core."),
    (r"^Microsoft\.AspNet\.Web\.Optimization|^System\.Web\.Optimization|^WebGrease$|^Antlr$", "low", 0.5, "Use static files plus a bundler (or WebOptimizer)."),
    (r"^Microsoft\.AspNet\.Identity\.|^Microsoft\.AspNet\.Identity$", "high", 4.0, "Move to ASP.NET Core Identity; the user store schema changes."),
    (r"^Microsoft\.Owin|^Owin$", "medium", 1.5, "Replace OWIN middleware with ASP.NET Core middleware and authentication handlers."),
    (r"^Microsoft\.AspNet\.SignalR", "medium", 2.0, "Move to ASP.NET Core SignalR (new client libraries too)."),
    (r"^Microsoft\.AspNet\.SessionState|^Microsoft\.AspNet\.Providers", "medium", 1.0, "Use ASP.NET Core session and identity providers."),
    (r"^Microsoft\.Web\.Infrastructure$|^Microsoft\.CodeDom\.Providers\.DotNetCompilerPlatform$|^Microsoft\.Net\.Compilers$", "low", 0.1, "Not needed on .NET 10; remove."),
    (r"^Microsoft\.ApplicationInsights\.Web$", "low", 0.5, "Use Microsoft.ApplicationInsights.AspNetCore."),
    (r"^(?:Autofac\.(?:Mvc5|WebApi2|Integration\.\w+)|Unity\.(?:Mvc|WebApi|AspNet\.WebApi)\w*|Ninject\.(?:Web|MVC)\w*|SimpleInjector\.Integration\.(?:Web|WebApi)\w*)",
     "medium", 1.0, "Use the container's ASP.NET Core integration (or the built-in container)."),
    (r"^Elmah", "low", 0.5, "Use ASP.NET Core logging and the developer exception page / a hosted error tracker."),
    (r"^Microsoft\.Practices\.EnterpriseLibrary", "high", 3.0, "Enterprise Library is retired; replace its blocks (data, logging, caching, validation)."),
    (r"^(?:Telerik\.Web\.UI|AjaxControlToolkit|DevExpress\.Web\b|Infragistics\.Web|ComponentArt|Obout)", "blocker", 10.0,
     "Web Forms control suite; needs a different UI stack (Blazor/MVC components from the vendor or a rebuild)."),
    (r"^(?:Microsoft\.ReportViewer\.WebForms|Microsoft\.ReportViewer\.Common|CrystalDecisions|CrystalReports)", "blocker", 8.0,
     "No Web Forms viewer on .NET 10; move reports to SSRS/Power BI embedding or a .NET 10 reporting library."),
    (r"^WindowsAzure\.Storage$|^Microsoft\.WindowsAzure\.ConfigurationManager$", "medium", 1.0, "Deprecated SDK; move to Azure.Storage.* and IConfiguration."),
]
PACKAGE_GROUP = {"blocker": "Framework-only UI or reporting components", "high": "Framework-only packages to replace",
                 "medium": "Framework-only packages with an ASP.NET Core equivalent", "low": "Framework-only packages to drop or swap"}

PROJECT_KIND_RULES = [
    ("Web Forms app", lambda p: p["webforms_pages"] > 0),
    ("ASP.NET MVC 5 app", lambda p: "System.Web.Mvc" in p["usings"]),
    ("ASP.NET Web API 2", lambda p: "System.Web.Http" in p["usings"]),
    ("WCF service", lambda p: p["svc_files"] > 0 or p["wcf_contracts"] > 0),
    ("Windows service", lambda p: bool(re.search(r"\bServiceBase\b", p["bases_text"]))),
    ("Windows Forms app", lambda p: "System.Windows.Forms" in p["usings"]),
    ("WPF app", lambda p: "System.Windows" in p["usings"] and "System.Windows.Controls" in p["usings"]),
    ("Console app", lambda p: (p["output_type"] or "").lower() == "exe"),
    ("Class library", lambda p: True),
]


def _unmapped_controls(p: dict, f: dict) -> None:
    """Phase 5.1: controls in Web Forms markup that the Razor Pages mapping does not cover (third-party suites, Login, Wizard...)."""
    from migration_assistant import webforms
    try:
        m = webforms.page_model(f["path"], f["content"])
    except Exception:
        return
    for c in m["controls"]:
        if c["category"] in ("unknown", "unsupported", "third_party") and len(p["wf_unmapped"]) < 400:
            p["wf_unmapped"].append({"file": f["path"], "line": c["line"], "text": f"{c['type']} ({c['id'] or 'no id'})"})


def _framework(tfms: list[str]) -> tuple[str, str]:
    """('net48', 'framework') / ('net8.0', 'modern') / ('netstandard2.0', 'standard')."""
    if not tfms:
        return "unknown", "unknown"
    tf = tfms[0].lower()
    if any(t.startswith("netstandard") for t in tfms) and len(tfms) == 1:
        return tf, "standard"
    if all(re.match(r"^net(?:coreapp|[5-9]\.|1\d\.)", t.lower()) for t in tfms):
        return tf, "modern"
    if any(re.match(r"^net(?:coreapp|[5-9]\.|1\d\.)", t.lower()) for t in tfms):
        return ";".join(tfms), "multi"
    return tf, "framework"


def _strip(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _score(findings: list[dict]) -> float:
    penalty = 0.0
    by_cat: dict[str, float] = defaultdict(float)
    caps: dict[str, float] = {}
    for f in findings:
        base, per, cap = PENALTY[f["severity"]]
        p = base + per * math.log2(max(1, f["count"]))
        key = f["category"]
        caps[key] = max(caps.get(key, 0), cap)
        by_cat[key] += p
    for cat, p in by_cat.items():
        penalty += min(p, caps[cat])
    return max(0.0, round(100 - penalty))


def _band(score: float) -> dict:
    for floor, bid, label, meaning in BANDS:
        if score >= floor:
            return {"id": bid, "label": label, "meaning": meaning}
    return {"id": "rewrite", "label": "Rewrite-level", "meaning": BANDS[-1][3]}


def _effort(days: float) -> dict:
    low, high = max(1, round(days * 0.7)), max(2, round(days * 1.5))
    for limit, size, label in EFFORT_BANDS:
        if days <= limit:
            return {"size": size, "label": label, "days": round(days, 1), "range": [low, high]}
    return {"size": "XL", "label": EFFORT_BANDS[-1][2], "days": round(days, 1), "range": [low, high]}


def _classic_asp_projects(views: list[dict]) -> list[dict]:
    """Each classic ASP site is a project to migrate: every page is rebuilt, so readiness starts low by design."""
    sites: dict[str, list[dict]] = defaultdict(list)
    for v in views:
        if v.get("asp"):
            sites[v["asp"].get("site") or ""].append(v)
    out = []
    for site, members in sites.items():
        pages = [v for v in members if v["kind"] == "classic_asp"]
        if not pages:
            continue
        a = [v["asp"] for v in members]
        lines = sum(x["lines"] for x in a)
        ev = lambda items: items[:10]  # noqa: E731
        findings = []

        def add(fid, category, title, severity, count, days, todo, evidence):
            findings.append({"id": fid, "category": category, "title": title, "severity": severity, "count": count, "days": round(days, 1), "todo": todo, "evidence": ev(evidence)})

        add("asp-pages", "Classic ASP", "Classic ASP pages to rebuild", "blocker", len(pages), 1.5 * len(pages) + 0.5 * (len(members) - len(pages)),
            "No upgrade path exists: rebuild each page as a Razor Page (or Blazor), moving include files into shared services and partials.",
            [{"file": v["path"], "line": 1, "text": v["name"]} for v in pages])
        com = sorted({c["progid"] for x in a for c in x["com"]}, key=str.lower)
        own_com = [c for c in com if not re.match(r"^(ADODB|Scripting|MSXML2|Microsoft\.XMLHTTP|CDO|WinHttp)\.", c, re.I)]
        if own_com:
            add("asp-com", "Classic ASP", "In-house or third-party COM components", "blocker", len(own_com), 3.0 * len(own_com),
                "Find the COM component's source or replace it: wrap it behind an interface, port it to .NET, or call it from a Windows-only service.",
                [{"file": v["path"], "line": c["line"], "text": c["progid"]} for v in members for c in v["asp"]["com"] if c["progid"] in own_com])
        std_com = [c for c in com if c not in own_com]
        if std_com:
            add("asp-ado", "Classic ASP", "ADO, FileSystemObject and other built-in COM objects", "medium", len(std_com), 0.5 * len(std_com),
                "Replace with .NET equivalents: ADO with Dapper or EF Core, FileSystemObject with System.IO, MSXML with System.Xml or HttpClient.",
                [{"file": v["path"], "line": c["line"], "text": c["progid"]} for v in members for c in v["asp"]["com"] if c["progid"] in std_com])
        inj = [(v["path"], s) for v in members for s in v["asp"]["sql_injection"]]
        if inj:
            add("asp-sql-injection", "Security", "SQL built from Request values", "high", len(inj), 0.25 * len(inj),
                "Use parameterised queries in the new code (Dapper or EF Core); fix the worst ones in the old site now.",
                [{"file": f, "line": s["line"], "text": s["text"]} for f, s in inj])
        dyn = [(v["path"], d) for v in members for d in v["asp"]["dynamic"]]
        if dyn:
            add("asp-dynamic", "Classic ASP", "Execute / Eval of dynamic script", "high", len(dyn), 1.0 * len(dyn),
                "Dynamic code has no C# equivalent; work out what it runs and write it explicitly.",
                [{"file": f, "line": d["line"], "text": d["call"]} for f, d in dyn])
        sess = sorted({s["key"] for x in a for s in x["session"] if s["scope"] == "Session"})
        if sess:
            add("asp-session", "Classic ASP", "Session state shared across pages", "medium", len(sess), 0.25 * len(sess),
                "Share Session between the old and new site while both run (a shared store or a token), then move to ASP.NET Core session or claims.",
                [{"file": "", "line": None, "text": k} for k in sess])
        dnav = [(v["path"], d) for v in members for d in v["asp"].get("dynamic_nav", [])]
        if dnav:
            add("asp-dynamic-nav", "Classic ASP", "Server.Execute / Transfer to a computed page", "medium", len(dnav), 0.5 * len(dnav),
                "The target page is built at run time, so the page graph is incomplete here; list the possible targets and route them explicitly.",
                [{"file": f, "line": d["line"], "text": d["text"]} for f, d in dnav])
        missing = [(v["path"], i) for v in members for i in v.get("partials", []) if not i.get("resolved")]
        if missing:
            add("asp-missing-includes", "Classic ASP", "Include files not found in this import", "medium", len(missing), 0.25 * len(missing),
                "Import the folders these includes come from (often a shared /inc folder on the server), or the pages cannot be fully assessed.",
                [{"file": f, "line": i["line"], "text": i["name"]} for f, i in missing])
        oern = sum(x["on_error_resume_next"] for x in a)
        if oern:
            add("asp-on-error", "Classic ASP", "On Error Resume Next", "low", oern, min(5, 0.05 * oern),
                "Errors are silently ignored today; the new code will surface them, so test the paths that relied on this.", [])
        findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], -f["days"]))
        score = _score(findings)
        days = max(1.0, lines / 4000.0) + 2 + sum(f["days"] for f in findings)
        out.append({
            "name": posixpath.basename(site) or "Classic ASP site", "path": site or "/", "framework": "Classic ASP (" + ", ".join(sorted({x["language"] for x in a})) + ")",
            "framework_family": "framework", "sdk_style": False, "kind": "Classic ASP site", "files": len(members), "lines": lines, "score": score, "band": _band(score),
            "effort": _effort(days), "blockers": sum(1 for f in findings if f["severity"] == "blocker"), "findings": findings,
            "categories": sorted({f["category"] for f in findings if f["severity"] in ("blocker", "high")}),
        })
    return out


def build_readiness(types: list[dict], views: list[dict], files: list[dict]) -> dict:
    projects: dict[str, dict] = {}
    csprojs = [f for f in files if f["path"].lower().endswith((".csproj", ".vbproj"))]
    props: dict[str, str] = defaultdict(str)
    for f in files:
        if re.match(r"^directory\.[\w.]*props$", posixpath.basename(f["path"]).lower()):   # Directory.Build.props, Directory.Packages.props
            props[posixpath.dirname(f["path"])] += f["content"]

    def inherited_tfm(d: str) -> str | None:
        while True:
            if d in props and (m := re.search(r"<TargetFrameworks?>([^<]+)</TargetFrameworks?>", props[d])):
                return m.group(1)
            if not d:
                return None
            d = posixpath.dirname(d)

    for f in csprojs:
        d = posixpath.dirname(f["path"])
        text = f["content"]
        sdk = re.search(r"<Project[^>]*\bSdk\s*=\s*\"([^\"]+)\"", text)
        tfm = re.search(r"<TargetFrameworks?>([^<]+)</TargetFrameworks?>", text)
        tfv = re.search(r"<TargetFrameworkVersion>\s*v?([\d.]+)\s*</TargetFrameworkVersion>", text)
        raw_tfm = tfm.group(1) if tfm else (None if tfv else inherited_tfm(d))
        tfms = [t.strip() for t in raw_tfm.split(";") if t.strip() and "$(" not in t] if raw_tfm else (["net" + tfv.group(1).replace(".", "")] if tfv else [])
        assumed_tfm = False
        if not tfms and not sdk and re.search(r"<Project\b[^>]*xmlns=\"http://schemas\.microsoft\.com/developer/msbuild/2003\"", text):
            tfms, assumed_tfm = ["net20"], True      # VS 2005 projects have no TargetFrameworkVersion: they target 2.0
        name = re.search(r"<AssemblyName>([^<]+)</AssemblyName>", text)
        out = re.search(r"<OutputType>([^<]+)</OutputType>", text)
        packages = [(m.group(1), m.group(2)) for m in re.finditer(r"<PackageReference\s+Include=\"([^\"]+)\"(?:\s+Version=\"([^\"]*)\")?", text)]
        refs = [r.split(",")[0].strip() for r in re.findall(r"<Reference\s+Include=\"([^\"]+)\"", text)]
        projects[d] = {
            "name": posixpath.splitext(posixpath.basename(f["path"]))[0] if not name else name.group(1), "path": f["path"], "dir": d,
            "sdk_style": bool(sdk), "project_sdk": sdk.group(1) if sdk else None, "target_frameworks": tfms, "output_type": out.group(1) if out else None,
            "packages": packages, "references": refs, "usings": set(), "files": 0, "lines": 0, "webforms_pages": 0, "user_controls": 0,
            "assumed_tfm": assumed_tfm, "dbml": [], "ajax_pages": [], "wf_unmapped": [],
            "svc_files": 0, "wcf_contracts": 0, "mvc_controllers": 0, "api_controllers": 0, "bases_text": "", "hits": defaultdict(list),
            "controller_ev": [],
        }
    for f in files:
        if posixpath.basename(f["path"]).lower() == "packages.config":
            d = posixpath.dirname(f["path"])
            if d in projects:
                projects[d]["packages"] += [(m.group(1), m.group(2)) for m in re.finditer(r"<package\s+id=\"([^\"]+)\"\s+version=\"([^\"]*)\"", f["content"])]
    dirs = sorted(projects, key=len, reverse=True)

    def owner(path: str) -> dict | None:
        for d in dirs:
            if not d or path.startswith(d + "/"):
                return projects[d]
        return None

    compiled = [(rid, re.compile(rx)) for rid, _, _, _, rx, _, _, _ in SOURCE_RULES]
    for f in files:
        p = owner(f["path"])
        if p is None:
            continue
        low = f["path"].lower()
        if low.endswith(".cs"):
            text = _strip(f["content"])
            p["files"] += 1
            p["lines"] += f["content"].count("\n") + 1
            for u in re.findall(r"^\s*using\s+(?:static\s+)?([\w.]+)\s*;", text, re.M):
                p["usings"].add(u)
            p["bases_text"] += " ".join(re.findall(r"\bclass\s+\w+[^{]*?:\s*([^{]+)\{", text))[:2000] + " "
            p["wcf_contracts"] += len(re.findall(r"\[\s*ServiceContract\b", text))
            for rid, rx in compiled:
                for m in rx.finditer(text):
                    if len(p["hits"][rid]) < 400:
                        line = text.count("\n", 0, m.start()) + 1
                        p["hits"][rid].append({"file": f["path"], "line": line, "text": f["content"].split("\n")[line - 1].strip()[:160]})
        elif low.endswith((".aspx", ".master")):
            p["webforms_pages"] += 1
            if re.search(r"<asp:(?:UpdatePanel|ScriptManager|UpdateProgress|Timer)\b", f["content"], re.I):
                p["ajax_pages"].append({"file": f["path"], "line": None, "text": "UpdatePanel / ScriptManager"})
            _unmapped_controls(p, f)
        elif low.endswith(".dbml"):
            tables = re.findall(r"<Table\s+Name=\"([^\"]+)\"", f["content"])
            p["dbml"].append({"file": f["path"], "line": None, "text": f"{len(tables)} tables: {', '.join(tables[:6])}"})
        elif low.endswith(".ascx"):
            p["user_controls"] += 1
            _unmapped_controls(p, f)
        elif low.endswith(".svc"):
            p["svc_files"] += 1
    for t in types:
        p = owner(t["file"])
        if p is None or t.get("layer") != "Controller":
            continue
        bases = " ".join(t.get("bases", []) + list(t.get("all_bases") or []))
        p["controller_ev"].append({"file": t["file"], "line": t.get("line"), "text": t["name"]})
        if "ApiController" in bases and "Controller " not in bases + " ":
            p["api_controllers"] += 1
        else:
            p["mvc_controllers"] += 1

    rules = {r[0]: r for r in SOURCE_RULES}
    out_projects = []
    for p in projects.values():
        if p["files"] == 0 and p["webforms_pages"] == 0:
            continue
        tf, family = _framework(p["target_frameworks"])
        if family == "unknown" and p["sdk_style"]:
            tf, family = "SDK-style (framework not set in files read)", "modern"
        findings: list[dict] = []

        def add(fid, category, title, severity, count, days, todo, evidence=None):
            findings.append({"id": fid, "category": category, "title": title, "severity": severity, "count": count, "days": round(days, 1), "todo": todo,
                             "evidence": (evidence or [])[:10]})

        # System.Web application models
        if p["webforms_pages"]:
            add("webforms", "System.Web", "Web Forms pages", "blocker", p["webforms_pages"] + p["user_controls"], 2.0 * p["webforms_pages"] + 1.0 * p["user_controls"],
                "Web Forms does not exist on .NET 10; rebuild pages as Razor Pages or Blazor (code-behind logic can often move to services first).",
                [{"file": v["path"], "line": 1, "text": v["name"]} for v in views if v["kind"] in ("webform", "user_control", "master_page") and owner(v["path"]) is p])
        if "System.Web.Mvc" in p["usings"]:
            add("mvc5", "System.Web", "ASP.NET MVC 5 controllers and views", "high", max(1, p["mvc_controllers"]), 0.75 * max(1, p["mvc_controllers"]) + 2,
                "Port to ASP.NET Core MVC: mostly mechanical (namespaces, ActionResult types, filters, bundling, Html helpers to tag helpers).", p["controller_ev"])
        if "System.Web.Http" in p["usings"]:
            add("webapi2", "System.Web", "ASP.NET Web API 2 controllers", "medium", max(1, p["api_controllers"]), 0.4 * max(1, p["api_controllers"]) + 1,
                "Port to ASP.NET Core controllers or minimal APIs: routing, filters and IHttpActionResult change.", p["controller_ev"])
        for rid, hits in p["hits"].items():
            if not hits:
                continue
            _, category, title, severity, _, per, cap, todo = rules[rid]
            add(rid, category, title, severity, len(hits), min(cap, per * len(hits)), todo, hits)
        if (p["svc_files"] or p["wcf_contracts"]) and not any(f["id"] == "wcf-host" for f in findings):
            add("wcf-host", "WCF server", "WCF service contracts hosted in IIS (.svc)", "blocker", max(p["svc_files"], p["wcf_contracts"]),
                min(20, 3.0 * max(p["svc_files"], p["wcf_contracts"])), rules["wcf-host"][7])
        # packages and assembly references
        pkg_hits: dict[str, list] = defaultdict(list)
        pkg_days: dict[str, float] = defaultdict(float)
        pkg_todo: dict[str, list] = defaultdict(list)
        # framework assemblies (System.*) are flagged through their use in code, not merely for being referenced
        names = [(n, v, "NuGet") for n, v in p["packages"]] + [(r, None, "assembly reference") for r in p["references"]
                                                               if not r.startswith(("System", "Microsoft.CSharp", "mscorlib"))]
        for n, v, kind in names:
            for rx, severity, days, todo in PACKAGE_RULES:
                if re.search(rx, n, re.I):
                    pkg_hits[severity].append({"file": p["path"], "line": None, "text": f"{n}{' ' + v if v else ''} ({kind})", "todo": todo})
                    pkg_days[severity] += days
                    if todo not in pkg_todo[severity]:
                        pkg_todo[severity].append(todo)
                    break
        for severity, hits in sorted(pkg_hits.items(), key=lambda kv: SEVERITY_ORDER[kv[0]]):
            days, todo = pkg_days[severity], " ".join(pkg_todo[severity][:4])
            short = [h["text"].split(" ")[0] for h in hits]
            add("packages", "Framework-only packages", f"{PACKAGE_GROUP[severity]}: {', '.join(short[:3])}{f' +{len(short) - 3}' if len(short) > 3 else ''}",
                severity, len(hits), days, todo, hits)
        if not p["sdk_style"]:
            add("project-format", "Project file", "Old-style .csproj (packages.config, non-SDK)", "low", 1, 1.0,
                "Convert to an SDK-style project (try-convert or the .NET Upgrade Assistant), moving packages.config to PackageReference.")
        old = next((OLD_FRAMEWORKS[t.lower()] for t in p["target_frameworks"] if t.lower() in OLD_FRAMEWORKS), None)
        if old and old < "4":
            add("clr2", "Old .NET Framework", f".NET Framework {old} (CLR 2)" + (", assumed: the project names no version" if p["assumed_tfm"] else ""), "high", 1,
                2.0 + p["lines"] / 10000.0,
                "Hop to .NET Framework 4.8 first, on the same servers: retarget, fix the few breaking changes, ship it. Then follow the 4.8 to .NET 10 path. "
                "Libraries, NuGet packages and tools for 2.0/3.5 are mostly gone, so skipping the hop makes every later step harder.",
                [{"file": p["path"], "line": None, "text": f"TargetFramework {p['target_frameworks'][0]}"}])
        elif old:
            add("old-4x", "Old .NET Framework", f".NET Framework {old} (out of support)", "low", 1, 0.5,
                "Retarget to 4.8 before converting: current packages and the migration tooling expect 4.6.2 or later.",
                [{"file": p["path"], "line": None, "text": f"TargetFramework {p['target_frameworks'][0]}"}])
        if p["dbml"] and not any(f["id"] == "linq-to-sql" for f in findings):
            add("linq-to-sql", "Data access", "LINQ to SQL", "high", len(p["dbml"]), min(15, 2.0 * len(p["dbml"])), rules["linq-to-sql"][7], p["dbml"])
        elif p["dbml"]:
            next(f for f in findings if f["id"] == "linq-to-sql")["evidence"] = (p["dbml"] + next(f for f in findings if f["id"] == "linq-to-sql")["evidence"])[:10]
        if p["wf_unmapped"]:
            kinds = sorted({e["text"].split(" ")[0] for e in p["wf_unmapped"]})
            add("webforms-unmapped", "System.Web", "Web Forms controls with no Razor Pages mapping", "high", len(p["wf_unmapped"]), min(15, 1.0 * len(p["wf_unmapped"])),
                "The Razor Pages generator leaves a TODO for these (" + ", ".join(kinds[:8]) + "): pick a replacement component or write the markup by hand.", p["wf_unmapped"][:200])
        if p["ajax_pages"]:
            add("aspnet-ajax", "System.Web", "ASP.NET AJAX (UpdatePanel, ScriptManager)", "medium", len(p["ajax_pages"]), min(10, 0.5 * len(p["ajax_pages"])),
                "Partial-page updates move to fetch/HTMX calls against Razor Pages handlers, or to Blazor components.", p["ajax_pages"])

        if family in ("modern",):
            # already there: report what's left (e.g. BinaryFormatter) without pretending it's a migration
            findings = [f for f in findings if f["id"] not in ("project-format",)]
        findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], -f["days"]))
        score = 100 if family == "modern" and not any(f["severity"] in ("blocker", "high") for f in findings) else _score(findings)
        size_days = max(1.0, p["lines"] / 4000.0) if family not in ("modern",) else 0.0     # project files, packages, build, smoke tests
        days = size_days + sum(f["days"] for f in findings) + (2 if family not in ("modern", "standard") and p["files"] else 0)
        kind = next(label for label, test in PROJECT_KIND_RULES if test(p))
        out_projects.append({
            "name": p["name"], "path": p["path"], "framework": tf, "framework_family": family, "sdk_style": p["sdk_style"], "kind": kind,
            "files": p["files"], "lines": p["lines"], "score": score, "band": _band(score) if family != "modern" else {"id": "modern", "label": "Already modern", "meaning": "Runs on modern .NET today"},
            "effort": _effort(days) if family != "modern" else {"size": "-", "label": "already on modern .NET", "days": round(sum(f["days"] for f in findings), 1), "range": [0, 0]},
            "blockers": sum(1 for f in findings if f["severity"] == "blocker"), "findings": findings,
            "categories": sorted({f["category"] for f in findings if f["severity"] in ("blocker", "high")}),
        })
    out_projects += _classic_asp_projects(views)
    out_projects.sort(key=lambda x: (x["framework_family"] == "modern", x["score"], x["name"].lower()))

    legacy = [p for p in out_projects if p["framework_family"] != "modern"]
    total_lines = sum(p["lines"] for p in legacy) or 1
    overall = round(sum(p["score"] * p["lines"] for p in legacy) / total_lines) if legacy else 100
    days = sum(p["effort"]["days"] for p in legacy)
    cat_counts: dict[str, int] = defaultdict(int)
    for p in legacy:
        for cat in {f["category"] for f in p["findings"] if f["severity"] in ("blocker", "high")}:
            cat_counts[cat] += 1   # projects affected
    summary = {
        "projects": len(out_projects), "legacy_projects": len(legacy), "modern_projects": len(out_projects) - len(legacy),
        "score": overall, "band": _band(overall) if legacy else {"id": "modern", "label": "Already modern", "meaning": "Every project runs on modern .NET"},
        "effort": _effort(days) if legacy else None,
        "blockers": sum(p["blockers"] for p in legacy),
        "projects_by_band": {b[1]: sum(1 for p in legacy if p["band"]["id"] == b[1]) for b in BANDS},
        "top_categories": sorted(cat_counts.items(), key=lambda kv: -kv[1]),
        "method": {
            "score": "100 minus a penalty for each blocker category found (blocker 22, high 10, medium 5, low 1.5, growing slowly with the number of occurrences and "
                     "capped per category). The codebase score is the average of its .NET Framework projects, weighted by lines of code.",
            "bands": [{"from": b[0], "id": b[1], "label": b[2], "meaning": b[3]} for b in BANDS],
            "effort": "Person-days: a base of one day per 4,000 lines (project files, packages, build, smoke tests), plus days per finding "
                      "(e.g. 2 per Web Forms page, 0.75 per MVC controller, 3 per WCF contract, 1 per BinaryFormatter use, capped per category). "
                      "Shown as a range from 0.7x to 1.5x.",
            "effort_bands": [{"size": s, "label": lbl, "max_days": lim if lim < 10**9 else None} for lim, s, lbl in EFFORT_BANDS],
            "caveat": "Planning estimate from static analysis, not a quote. Tests, deployment, data migration and team familiarity are not included.",
        },
    }
    return {"projects": out_projects, "summary": summary}
