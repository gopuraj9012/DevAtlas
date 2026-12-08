"""Phase 3: a .NET 10 copy of each project, side by side in src.net10/ (the old projects are not touched).

  3.1 scaffold        new SDK project per source project (Web, Worker, console, desktop, library), same folder layout
  3.2 Program.cs      from Global.asax, RouteConfig, WebApiConfig, FilterConfig, BundleConfig, web.config auth and DI registrations
  3.3 config          web.config / app.config appSettings and connectionStrings to appsettings.json (+ transforms); secrets
                      are replaced by placeholders, never copied
  3.6 Razor           bundles to <link>/<script>, Views/web.config to _ViewImports.cshtml, System.Web-only view code flagged
  3.7 recipes         Windows service to Worker Service (UseWindowsService); EF6 kept on EntityFramework 6.5
  3.8 package map     packages.config / PackageReference to their .NET 10 equivalents

C# rewrites (3.4 MVC, 3.5 Web API) are done afterwards by the Roslyn analyzer's `convert` command; the build-fix loop (3.9)
lives in runner.py. Everything here is plain file generation and is unit-tested without .NET.
"""
from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from .convert import WEB_GUID, WPF_GUID, _children, _local, _text, is_sdk_style

OUT_DIR = "src.net10"
TFM = "net10.0"
EXT_VERSION = "10.0.0"   # Microsoft.Extensions.* / System.* packages that ship with .NET 10
SKIP_DIRS = {"bin", "obj", "packages", ".vs", ".git", "node_modules", "testresults", OUT_DIR}
STATIC_DIRS = ("content", "scripts", "fonts", "images", "img", "css", "js", "lib", "assets")
STATIC_EXT = {".css", ".js", ".map", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff", ".woff2", ".ttf", ".eot", ".otf", ".webp", ".json", ".txt", ".pdf"}
APP_START_DROP = {"routeconfig.cs", "bundleconfig.cs", "filterconfig.cs", "webapiconfig.cs"}   # their content moves into Program.cs
UNSUPPORTED_KINDS = {"Classic ASP site": "the classic ASP step", "WCF service": "the CoreWCF step"}
CODE_BEHIND_EXT = (".aspx.cs", ".ascx.cs", ".master.cs", ".designer.cs", ".ashx.cs", ".asmx.cs", ".aspx.vb", ".ascx.vb", ".master.vb")

# 3.8 package map: id (lower) -> (new id, version) to keep or swap, None to drop, with the reason
DROP = None
PACKAGE_MAP: dict[str, tuple] = {
    "microsoft.aspnet.mvc": (DROP, "ASP.NET Core MVC is part of the shared framework"),
    "microsoft.aspnet.razor": (DROP, "part of ASP.NET Core"),
    "microsoft.aspnet.webpages": (DROP, "part of ASP.NET Core"),
    "microsoft.aspnet.web.optimization": (DROP, "bundles became <link>/<script> tags; use a bundler (or WebOptimizer) if you need minification"),
    "webgrease": (DROP, "only used by System.Web.Optimization"),
    "antlr": (DROP, "only used by System.Web.Optimization"),
    "microsoft.web.infrastructure": (DROP, "System.Web only"),
    "microsoft.codedom.providers.dotnetcompilerplatform": (DROP, "Razor is compiled at build time on .NET 10"),
    "microsoft.net.compilers": (DROP, "the .NET 10 SDK has the compiler"),
    "microsoft.net.compilers.toolset": (DROP, "the .NET 10 SDK has the compiler"),
    "microsoft.aspnet.telemetrycorrelation": (DROP, "built into ASP.NET Core"),
    "microsoft.aspnet.cors": (DROP, "use builder.Services.AddCors()"),
    "microsoft.aspnet.webapi.cors": (DROP, "use builder.Services.AddCors()"),
    "microsoft.applicationinsights.web": (("Microsoft.ApplicationInsights.AspNetCore", "2.22.0"), "the ASP.NET Core package; call builder.Services.AddApplicationInsightsTelemetry()"),
    "entityframework": (("EntityFramework", "6.5.1"), "EF6 runs on .NET 10 from 6.4; kept on EF 6.5 for now (EF Core is a later, separate step)"),
    "newtonsoft.json": (("Newtonsoft.Json", "13.0.3"), "kept"),
    "dapper": (("Dapper", "2.1.35"), "kept"),
    "system.data.sqlclient": (("Microsoft.Data.SqlClient", "6.0.1"), "the supported SQL Server driver; change `using System.Data.SqlClient` to `Microsoft.Data.SqlClient`"),
    "log4net": (("log4net", "3.0.3"), "kept; configure it in Program.cs (log4net.config is not read automatically)"),
    "nlog": (("NLog.Web.AspNetCore", "5.3.14"), "NLog for ASP.NET Core; nlog.config is kept"),
    "serilog": (("Serilog.AspNetCore", "8.0.3"), "Serilog for ASP.NET Core"),
    "autofac": (("Autofac.Extensions.DependencyInjection", "10.0.0"), "registrations were moved to builder.Services where they were simple"),
    "autofac.mvc5": (DROP, "use Autofac.Extensions.DependencyInjection"),
    "autofac.webapi2": (DROP, "use Autofac.Extensions.DependencyInjection"),
    "unity": (DROP, "registrations were moved to builder.Services"),
    "unity.container": (DROP, "registrations were moved to builder.Services"),
    "unity.abstractions": (DROP, "registrations were moved to builder.Services"),
    "unity.mvc": (DROP, "registrations were moved to builder.Services"),
    "unity.mvc5": (DROP, "registrations were moved to builder.Services"),
    "unity.aspnet.webapi": (DROP, "registrations were moved to builder.Services"),
    "unity.webapi": (DROP, "registrations were moved to builder.Services"),
    "simpleinjector.integration.web.mvc": (("SimpleInjector.Integration.AspNetCore.Mvc", "5.5.0"), "ASP.NET Core integration"),
    "swashbuckle": (("Swashbuckle.AspNetCore", "7.2.0"), "call builder.Services.AddSwaggerGen() and app.UseSwagger()"),
    "swashbuckle.core": (("Swashbuckle.AspNetCore", "7.2.0"), "call builder.Services.AddSwaggerGen() and app.UseSwagger()"),
    "automapper": (("AutoMapper", "13.0.1"), "check the profile API changes since your version"),
    "fluentvalidation": (("FluentValidation.AspNetCore", "11.3.0"), "ASP.NET Core integration"),
    "system.net.http": (DROP, "part of .NET 10"),
    "system.valuetuple": (DROP, "part of .NET 10"),
    "system.memory": (DROP, "part of .NET 10"),
    "system.buffers": (DROP, "part of .NET 10"),
    "system.runtime.compilerservices.unsafe": (DROP, "part of .NET 10"),
    "system.threading.tasks.extensions": (DROP, "part of .NET 10"),
    "microsoft.bcl.asyncinterfaces": (DROP, "part of .NET 10"),
    "system.text.json": (DROP, "part of .NET 10"),
}
DROP_PREFIXES = {   # whole families
    "microsoft.aspnet.webapi": "ASP.NET Core includes Web API",
    "microsoft.aspnet.identity": "move to ASP.NET Core Identity (Microsoft.AspNetCore.Identity.EntityFrameworkCore) by hand: the schema changed",
    "microsoft.owin": "OWIN middleware is replaced by ASP.NET Core middleware",
    "owin": "OWIN middleware is replaced by ASP.NET Core middleware",
    "jquery": "client files are copied to wwwroot",
    "bootstrap": "client files are copied to wwwroot",
    "modernizr": "client files are copied to wwwroot",
    "respond": "client files are copied to wwwroot",
    "microsoft.jquery.unobtrusive": "client files are copied to wwwroot",
    "microsoft.aspnet.signalr": "move to ASP.NET Core SignalR by hand (clients change too)",
}
# GAC references of old projects -> what .NET 10 needs
REFERENCE_MAP = {
    "system.configuration": ("System.Configuration.ConfigurationManager", EXT_VERSION),
    "system.serviceprocess": ("System.ServiceProcess.ServiceController", EXT_VERSION),
    "system.drawing": ("System.Drawing.Common", EXT_VERSION),
    "system.runtime.caching": ("System.Runtime.Caching", EXT_VERSION),
    "system.directoryservices": ("System.DirectoryServices", EXT_VERSION),
    "system.directoryservices.accountmanagement": ("System.DirectoryServices.AccountManagement", EXT_VERSION),
    "system.management": ("System.Management", EXT_VERSION),
    "system.data.sqlclient": ("Microsoft.Data.SqlClient", "6.0.1"),
}


# ------------------------------------------------------------------ reading the old project

def read_project(text: str, files_on_disk: list[str]) -> dict:
    """What we need from an old (or SDK-style .NET Framework) project file. `files_on_disk` are relative to its folder."""
    out = {"sdk": is_sdk_style(text), "guids": "", "props": {}, "compile": [], "content": [], "refs": [], "hint_refs": [], "project_refs": [], "packages": []}
    root = ET.fromstring(text.lstrip("﻿"))
    for pg in _children(root, "PropertyGroup"):
        for c in pg:
            name = _local(c.tag)
            if name == "ProjectTypeGuids":
                out["guids"] = (c.text or "").lower()
            elif c.text and not pg.get("Condition") and name not in out["props"]:
                out["props"][name] = c.text.strip()
    for ig in _children(root, "ItemGroup"):
        for item in ig:
            kind, inc = _local(item.tag), (item.get("Include") or "").replace("\\", "/")
            if kind == "Compile" and inc:
                out["compile"].append(inc)
            elif kind == "Content" and inc:
                out["content"].append(inc)
            elif kind == "Reference" and inc:
                name = inc.split(",")[0].strip()
                hint = _text(item, "HintPath")
                if hint and re.search(r"(^|[/\\])packages[/\\]", hint, re.I):
                    m = re.search(r"packages[/\\]([A-Za-z][\w.]*?)\.(\d+(?:\.\d+)+[\w.-]*)[/\\]", hint, re.I)
                    if m and not any(p[0].lower() == m.group(1).lower() for p in out["packages"]):
                        out["packages"].append((m.group(1), m.group(2)))
                elif hint:
                    out["hint_refs"].append((name, hint.replace("\\", "/")))
                else:
                    out["refs"].append(name)
            elif kind == "ProjectReference" and inc:
                out["project_refs"].append(inc)
            elif kind == "PackageReference" and inc:
                version = item.get("Version") or _text(item, "Version") or ""
                out["packages"].append((item.get("Include"), version))
    if out["sdk"]:
        out["compile"] = [f for f in files_on_disk if f.lower().endswith(".cs") and not re.match(r"^(bin|obj)/", f, re.I)]
    return out


def merge_packages_config(info: dict, packages_config: str | None) -> None:
    if not packages_config:
        return
    have = {p[0].lower() for p in info["packages"]}
    for m in re.finditer(r"<package\b([^>]*)/?>", packages_config):
        a = dict(re.findall(r"(\w+)\s*=\s*\"([^\"]*)\"", m.group(1)))
        if a.get("id") and a["id"].lower() not in have:
            info["packages"].append((a["id"], a.get("version", "")))
            have.add(a["id"].lower())


def classify(info: dict, kind: str, sources: dict[str, str]) -> str:
    """web | worker | console | desktop | library"""
    guids = info["guids"]
    refs = {r.lower() for r in info["refs"]}
    out_type = (info["props"].get("OutputType") or "Library").lower()
    pkgs = {p[0].lower() for p in info["packages"]}
    if WEB_GUID in guids or kind in ("ASP.NET MVC 5 app", "ASP.NET Web API 2") or "global.asax.cs" in {k.lower().rsplit("/", 1)[-1] for k in sources}:
        return "web"
    if WPF_GUID in guids or "system.windows.forms" in refs or "presentationframework" in refs:
        return "desktop"
    if out_type in ("exe", "winexe") and any(re.search(r":\s*(System\.ServiceProcess\.)?ServiceBase\b", s) for s in sources.values()):
        return "worker"
    if out_type in ("exe", "winexe"):
        return "console"
    if "microsoft.aspnet.mvc" in pkgs or "microsoft.aspnet.webapi.core" in pkgs:
        return "library"   # a library with controllers: still a library, with the ASP.NET Core framework reference
    return "library"


# ------------------------------------------------------------------ 3.8 packages

def map_packages(packages: list[tuple[str, str]], refs: list[str], sources: dict[str, str] | None = None) -> tuple[list[tuple[str, str]], list[str]]:
    """`sources` (path -> code) limits GAC references to the ones the code really uses."""
    code = "\n".join((sources or {}).values())

    def used(ns: str) -> bool:
        return sources is None or re.search(rf"\b{re.escape(ns)}\b", code) is not None
    keep: dict[str, tuple[str, str]] = {}
    notes: list[str] = []
    for pid, version in packages:
        low = pid.lower()
        rule = PACKAGE_MAP.get(low)
        prefix = next((v for k, v in DROP_PREFIXES.items() if low == k or low.startswith(k + ".")), None)
        if rule is None and prefix:
            notes.append(f"{pid}: removed ({prefix}).")
        elif rule is None:
            keep[low] = (pid, version)
            notes.append(f"{pid} {version}: kept as is; check it supports .NET 10.")
        elif rule[0] is DROP:
            notes.append(f"{pid}: removed ({rule[1]}).")
        else:
            new_id, new_v = rule[0]
            keep[new_id.lower()] = (new_id, new_v)
            if new_id.lower() != low or new_v != version:
                notes.append(f"{pid} {version} -> {new_id} {new_v}: {rule[1]}.")
    for r in refs:
        hit = REFERENCE_MAP.get(r.lower())
        if not used(r):
            continue
        if hit and hit[0].lower() not in keep:
            keep[hit[0].lower()] = hit
            notes.append(f"Reference {r} -> package {hit[0]} {hit[1]}.")
        elif r.lower() in ("system.servicemodel", "system.web.services"):
            notes.append(f"Reference {r}: WCF/ASMX is phase 6; the code that uses it will not build yet.")
    return sorted(keep.values(), key=lambda p: p[0].lower()), notes


# ------------------------------------------------------------------ 3.3 config

SECRET_KEY = re.compile(r"(password|passwd|pwd|secret|apikey|api_key|token|clientsecret|privatekey)", re.I)
SECRET_IN_CONN = re.compile(r"((?:password|pwd)\s*=\s*)([^;]*)", re.I)
PLACEHOLDER = "SET-IN-USER-SECRETS-OR-ENVIRONMENT"


def _attrs(tag: str) -> dict:
    return {k: v for k, v in re.findall(r'([\w:]+)\s*=\s*"([^"]*)"', tag)}


def config_to_json(text: str) -> tuple[dict, list[str], dict]:
    """web.config/app.config -> (appsettings dict, notes, facts {auth, login_url, session, custom_errors})."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    data: dict = {"Logging": {"LogLevel": {"Default": "Information", "Microsoft.AspNetCore": "Warning"}}, "AllowedHosts": "*"}
    notes: list[str] = []
    facts: dict = {}
    settings, conns = {}, {}
    app = re.search(r"<appSettings\b[^>]*>(.*?)</appSettings>", text, re.S | re.I)
    for m in re.finditer(r"<add\b([^>]*)/?>", app.group(1) if app else ""):
        a = _attrs(m.group(1))
        if "key" in a:
            if a["key"].lower().startswith(("webpages:", "clientvalidationenabled", "unobtrusivejavascriptenabled")):
                continue   # MVC 5 switches with no meaning on .NET 10
            secret = SECRET_KEY.search(a["key"]) and a.get("value")
            settings[a["key"]] = PLACEHOLDER if secret else a.get("value", "")
            if secret:
                notes.append(f"appSettings '{a['key']}' looks like a secret: not copied. Set it with `dotnet user-secrets` or an environment variable.")
    cs = re.search(r"<connectionStrings\b[^>]*>(.*?)</connectionStrings>", text, re.S | re.I)
    for m in re.finditer(r"<add\b([^>]*)/?>", cs.group(1) if cs else ""):
        a = _attrs(m.group(1))
        if "name" in a:
            value = a.get("connectionString", "")
            if SECRET_IN_CONN.search(value):
                value = SECRET_IN_CONN.sub(lambda x: x.group(1) + PLACEHOLDER, value)
                notes.append(f"Connection string '{a['name']}' has a password: replaced by a placeholder. Keep the real one in user secrets or the environment.")
            if "metadata=res://" in value.lower():
                notes.append(f"Connection string '{a['name']}' is an EF6 EDMX string; EF6 on .NET 10 needs the model loaded from code or the .edmx resources embedded.")
            conns[a["name"]] = value
    if settings:
        data["AppSettings"] = settings
    if conns:
        data["ConnectionStrings"] = conns
    auth = re.search(r"<authentication\b([^>]*)>(.*?)</authentication>|<authentication\b([^>]*)/>", text, re.S | re.I)
    if auth:
        mode = _attrs(auth.group(1) or auth.group(3) or "").get("mode", "").lower()
        facts["auth"] = mode
        forms = re.search(r"<forms\b([^>]*)/?>", auth.group(2) or "", re.I)
        if forms:
            facts["login_url"] = _attrs(forms.group(1)).get("loginUrl")
    if re.search(r"<sessionState\b[^>]*mode=\"(?!Off)", text, re.I):
        facts["session"] = True
    known = {"configuration", "configsections", "appsettings", "connectionstrings", "system.web", "system.webserver", "runtime", "system.codedom",
             "startup", "entityframework", "system.diagnostics", "location", "system.net", "system.web.extensions"}
    sections = re.search(r"<configSections>(.*?)</configSections>", text, re.S | re.I)
    for m in re.finditer(r"<section\b([^>]*)/?>", sections.group(1) if sections else ""):
        name = _attrs(m.group(1)).get("name", "")
        if name and name.lower() not in known:
            notes.append(f"Custom config section '{name}': move it to appsettings.json and an IOptions class by hand.")
    if re.search(r"<system\.serviceModel>", text, re.I):
        notes.append("system.serviceModel (WCF) settings are not converted (phase 6).")
    return data, notes, facts


def transform_to_json(text: str) -> dict:
    """Web.Release.config style transforms -> the values they set (appSettings and connectionStrings only)."""
    out: dict = {}
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    for section, attr, value_attr, key in (("appSettings", "key", "value", "AppSettings"), ("connectionStrings", "name", "connectionString", "ConnectionStrings")):
        block = re.search(rf"<{section}\b[^>]*>(.*?)</{section}>", text, re.S | re.I)
        for m in re.finditer(r"<add\b([^>]*)/?>", block.group(1) if block else ""):
            a = _attrs(m.group(1))
            if a.get(attr) and value_attr in a and "xdt:Transform" in a and a["xdt:Transform"].lower().startswith(("setattributes", "replace", "insert")):
                v = a[value_attr]
                if key == "ConnectionStrings" and SECRET_IN_CONN.search(v):
                    v = SECRET_IN_CONN.sub(lambda x: x.group(1) + PLACEHOLDER, v)
                if key == "AppSettings" and SECRET_KEY.search(a[attr]):
                    v = PLACEHOLDER
                out.setdefault(key, {})[a[attr]] = v
    return out


# ------------------------------------------------------------------ 3.2 Program.cs

def _strip_comments(cs: str) -> str:
    return re.sub(r"//[^\n]*|/\*.*?\*/", "", cs, flags=re.S)


def _call_args(cs: str, name: str) -> list[str]:
    """The argument text of each call to `name(` (balanced parentheses)."""
    out = []
    for m in re.finditer(rf"\b{re.escape(name)}\s*\(", cs):
        depth, i = 1, m.end()
        while i < len(cs) and depth:
            depth += {"(": 1, ")": -1}.get(cs[i], 0)
            i += 1
        out.append(cs[m.end():i - 1])
    return out


def _split_args(args: str) -> list[str]:
    parts, depth, cur, quote = [], 0, "", None
    for ch in args:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _anon(obj: str) -> list[tuple[str, str]]:
    m = re.search(r"new\s*\{(.*)\}", obj, re.S)
    return [(k.strip(), v.strip()) for k, v in (p.split("=", 1) for p in _split_args(m.group(1)) if "=" in p)] if m else []


def parse_routes(route_config: str) -> tuple[list[dict], list[str]]:
    cs = _strip_comments(route_config)
    routes, notes = [], []
    for args in _call_args(cs, "MapRoute"):
        named, positional = {}, []
        for a in _split_args(args):
            m = re.match(r"^(\w+)\s*:\s*(.*)$", a, re.S)
            if m and not a.startswith("new"):
                named[m.group(1)] = m.group(2).strip()
            else:
                positional.append(a)
        order = ["name", "url", "defaults", "constraints", "namespaces"]
        for k, v in zip([o for o in order if o not in named], positional):
            named[k] = v
        name = re.sub(r'^@?"|"$', "", named.get("name", '"route"'))
        url = re.sub(r'^@?"|"$', "", named.get("url", '""'))
        defaults = _anon(named.get("defaults", ""))
        optional = {k for k, v in defaults if v.endswith("UrlParameter.Optional")}
        pattern = re.sub(r"\{(\*?)(\w+)\}", lambda m: "{" + m.group(1) + m.group(2) + ("?" if m.group(2) in optional and not m.group(1) else "") + "}", url)
        kept = [(k, v) for k, v in defaults if k not in optional]
        routes.append({"name": name, "pattern": pattern, "defaults": kept, "constraints": named.get("constraints")})
        if "namespaces" in named:
            notes.append(f"Route '{name}' limits controller namespaces; ASP.NET Core ignores that (check for duplicate controller names).")
    for args in _call_args(cs, "IgnoreRoute"):
        notes.append(f"IgnoreRoute({args.strip()}) dropped: ASP.NET Core does not route those requests to MVC anyway.")
    attribute = "MapMvcAttributeRoutes" in cs
    return routes, notes + (["Attribute routes ([Route]) are served by app.MapControllers()."] if attribute else [])


def parse_api_route(webapi_config: str) -> str | None:
    cs = _strip_comments(webapi_config)
    for args in _call_args(cs, "MapHttpRoute"):
        m = re.search(r'routeTemplate\s*:\s*"([^"]+)"', args) or re.search(r'^\s*"[^"]*"\s*,\s*"([^"]+)"', args)
        if m:
            return m.group(1)
    return None


def parse_filters(filter_config: str) -> tuple[list[str], list[str]]:
    cs = _strip_comments(filter_config)
    ns_m = re.search(r"^\s*namespace\s+([\w.]+)", cs, re.M)
    ns = ns_m.group(1) if ns_m else ""
    filters, notes = [], []
    for args in _call_args(cs, "Add"):
        m = re.match(r"\s*new\s+([\w.]+)\s*\((.*)\)\s*$", args, re.S)
        if not m:
            continue
        cls = m.group(1).rsplit(".", 1)[-1]
        if cls == "HandleErrorAttribute":
            notes.append("HandleErrorAttribute became app.UseExceptionHandler with the shared Error view.")
        elif cls == "AuthorizeAttribute":
            filters.append("new Microsoft.AspNetCore.Mvc.Authorization.AuthorizeFilter()")
        elif cls == "RequireHttpsAttribute":
            filters.append("new Microsoft.AspNetCore.Mvc.RequireHttpsAttribute()")
        else:
            typ = m.group(1)
            if ns and not typ.startswith(("System.", "Microsoft.", "global::")):
                typ = f"global::{ns}.{typ}"   # Program.cs has no namespace: make the name absolute
            filters.append(f"new {typ}({m.group(2)})")
            notes.append(f"Global filter {cls} kept: it must implement the ASP.NET Core filter interfaces (the rewriter maps ActionFilterAttribute).")
    return filters, notes


DI_PATTERNS = [   # (regex, service group, implementation group, lifetime resolver)
    (r"\.RegisterType<\s*([\w.<>]+)\s*,\s*([\w.<>]+)\s*>\s*\(([^;]*)\)", 1, 2, lambda x: "Singleton" if "ContainerControlled" in x or "Singleton" in x else "Scoped" if "Hierarchical" in x or "PerRequest" in x else "Transient"),
    (r"\.RegisterType<\s*([\w.<>]+)\s*>\s*\(\s*\)\s*\.As<\s*([\w.<>]+)\s*>\s*\(\s*\)([^;]*)", 2, 1, lambda x: "Singleton" if "SingleInstance" in x else "Scoped" if "PerRequest" in x or "PerLifetimeScope" in x else "Transient"),
    (r"\.Register<\s*([\w.<>]+)\s*,\s*([\w.<>]+)\s*>\s*\(([^;]*)\)", 1, 2, lambda x: "Singleton" if "Singleton" in x else "Scoped" if "Scoped" in x else "Transient"),
    (r"\.Bind<\s*([\w.<>]+)\s*>\s*\(\s*\)\s*\.To<\s*([\w.<>]+)\s*>\s*\(\s*\)([^;]*)", 1, 2, lambda x: "Singleton" if "Singleton" in x else "Scoped" if "Request" in x else "Transient"),
]


DI_USING_SKIP = re.compile(r"^(System\.Web|Unity|Autofac\.Integration|SimpleInjector\.Integration|Ninject\.Web|Microsoft\.Practices)")


def parse_di(sources: dict[str, str], usings: set[str] | None = None) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Registrations from Unity/Autofac/Simple Injector/Ninject set-up. `usings` collects the namespaces those files import."""
    regs, notes, seen = [], [], set()
    for path, text in sources.items():
        cs = _strip_comments(text)
        found = False
        for rx, si, ii, life in DI_PATTERNS:
            for m in re.finditer(rx, cs):
                found = True
                key = (m.group(si), m.group(ii))
                if key not in seen:
                    seen.add(key)
                    regs.append((life(m.group(0)), m.group(si), m.group(ii)))
        if found and usings is not None:
            usings.update(u for u in re.findall(r"^\s*using\s+([\w.]+)\s*;", cs, re.M) if not DI_USING_SKIP.match(u))
        if re.search(r"\b(UnityContainer|ContainerBuilder|new\s+Container\s*\(|StandardKernel)\b", cs):
            notes.append(f"{path}: container set-up found; simple registrations were moved to builder.Services, check the rest (factories, named registrations).")
    return regs, notes


def _namespaces(sources: dict[str, str]) -> list[str]:
    return sorted({m.group(1) for s in sources.values() for m in re.finditer(r"^\s*namespace\s+([\w.]+)", s, re.M)})


def program_web(name: str, routes: list[dict], api_route: str | None, filters: list[str], di: list[tuple[str, str, str]], facts: dict,
                has_views: bool, has_api: bool, namespaces: list[str], shims: dict, pages: bool = False, controllers: bool = True) -> str:
    L = ["// Generated by DevAtlas Migration Assistant from Global.asax, App_Start and web.config. Review before merging.",
         "using Microsoft.AspNetCore.Builder;", "using Microsoft.AspNetCore.Hosting;", "using Microsoft.Extensions.DependencyInjection;", "using Microsoft.Extensions.Hosting;"]
    if facts.get("auth") == "forms":
        L.append("using Microsoft.AspNetCore.Authentication.Cookies;")
    if facts.get("auth") == "windows":
        L.append("using Microsoft.AspNetCore.Authentication.Negotiate;")
    L += [f"using {n};" for n in namespaces]
    L += ["", "var builder = WebApplication.CreateBuilder(args);", ""]
    if pages:
        L.append("builder.Services.AddRazorPages(); // Web Forms pages became Razor Pages (phase 5.2)")
    if controllers or not pages:
        mvc = "AddControllersWithViews" if has_views else "AddControllers"
        opts = "".join(f"\n    options.Filters.Add({f});" for f in filters)
        L.append(f"builder.Services.{mvc}(options =>\n{{{opts}\n}})")
        L.append("    // MVC 5 and Web API 2 wrote JSON with the C# property names; keep that so clients see the same JSON")
        if has_api:
            L.append("    .AddJsonOptions(o => o.JsonSerializerOptions.PropertyNamingPolicy = null)")
            L.append("    // Web API 2 did not answer invalid models with 400 by itself, and returned empty 404/400 bodies: keep that")
            L.append("    .ConfigureApiBehaviorOptions(o => { o.SuppressModelStateInvalidFilter = true; o.SuppressMapClientErrors = true; });")
        else:
            L.append("    .AddJsonOptions(o => o.JsonSerializerOptions.PropertyNamingPolicy = null);")
    if shims.get("httpcontext"):
        L.append("builder.Services.AddHttpContextAccessor();")
    if facts.get("session"):
        L += ["builder.Services.AddDistributedMemoryCache();", "builder.Services.AddSession(); // ASP.NET Core session stores strings/bytes: see the TODOs in the code"]
    if facts.get("auth") == "forms":
        login = facts.get("login_url") or "/Account/Login"
        login = "/" + login.lstrip("~/")
        L.append(f'builder.Services.AddAuthentication(CookieAuthenticationDefaults.AuthenticationScheme).AddCookie(o => o.LoginPath = "{login}");')
    elif facts.get("auth") == "windows":
        L.append("builder.Services.AddAuthentication(NegotiateDefaults.AuthenticationScheme).AddNegotiate();")
    if di:
        L.append("")
        L.append("// registrations found in the old DI container set-up")
        L += [f"builder.Services.Add{life}<{svc}, {impl}>();" if svc != impl else f"builder.Services.Add{life}<{impl}>();" for life, svc, impl in di]
    L += ["", "var app = builder.Build();", ""]
    L += ["if (!app.Environment.IsDevelopment())", "{", '    app.UseExceptionHandler("/error");', "    app.UseHsts();", "}", "",
          "app.UseHttpsRedirection();", "app.UseStaticFiles();", "app.UseRouting();"]
    if facts.get("session"):
        L.append("app.UseSession();")
    if facts.get("auth") in ("forms", "windows"):
        L.append("app.UseAuthentication();")
    L += ["app.UseAuthorization();", ""]
    for r in routes:
        args = [f'name: "{r["name"]}"', f'pattern: "{r["pattern"]}"']
        if r["defaults"]:
            args.append("defaults: new { " + ", ".join(f"{k} = {v}" for k, v in r["defaults"]) + " }")
        if r.get("constraints"):
            args.append(f"constraints: {r['constraints']}")
        L.append(f"app.MapControllerRoute({', '.join(args)});")
    if not routes and has_views:
        L.append('app.MapControllerRoute(name: "default", pattern: "{controller=Home}/{action=Index}/{id?}");')
    if controllers or not pages:
        L.append("app.MapControllers();")
    if pages:
        L.append("app.MapRazorPages();")
    if api_route:
        L.append(f'// Web API route "{api_route}" became [Route] attributes on the API controllers.')
    L += ["", "app.Run();", ""]
    return "\n".join(L)


ERROR_CONTROLLER = """// Generated by DevAtlas Migration Assistant: replaces MVC 5's HandleErrorAttribute (see app.UseExceptionHandler in Program.cs).
using Microsoft.AspNetCore.Mvc;

namespace DevAtlas.Migration
{
    public class DevAtlasErrorController : Controller
    {
        [Route("/error")]
        [ApiExplorerSettings(IgnoreApi = true)]
        public IActionResult Error() => View("~/Views/Shared/Error.cshtml");
    }
}
"""

WORKER_ADAPTER = """// Generated by DevAtlas Migration Assistant: runs the existing ServiceBase class inside a .NET 10 Worker Service, so the
// service code is unchanged. Later you can move its OnStart/OnStop logic into ExecuteAsync and drop this adapter.
using System;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Hosting;

namespace DevAtlas.Migration
{
    public sealed class ServiceBaseAdapter<TService> : BackgroundService where TService : System.ServiceProcess.ServiceBase, new()
    {
        private readonly TService _service = new TService();

        protected override Task ExecuteAsync(CancellationToken stoppingToken)
        {
            Call("OnStart", new object[] { Environment.GetCommandLineArgs() });
            stoppingToken.Register(() => Call("OnStop", Array.Empty<object>()));
            return Task.Delay(Timeout.Infinite, stoppingToken).ContinueWith(_ => { }, TaskScheduler.Default);
        }

        private void Call(string method, object[] args)
        {
            var m = typeof(TService).GetMethod(method, BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
            m?.Invoke(_service, m.GetParameters().Length == 0 ? null : args);
        }
    }
}
"""

APPCONFIG = """// Generated by DevAtlas Migration Assistant: ConfigurationManager-style reads backed by appsettings.json (plus
// appsettings.{Environment}.json and environment variables), so code keeps working while you move it to IOptions.
// Internal on purpose: every project gets its own copy and reads the running app's appsettings.json.
using System;
using Microsoft.Extensions.Configuration;

namespace DevAtlas.Migration
{
    internal static class AppConfig
    {
        private static readonly Lazy<IConfiguration> _configuration = new Lazy<IConfiguration>(() =>
        {
            var env = Environment.GetEnvironmentVariable("ASPNETCORE_ENVIRONMENT") ?? Environment.GetEnvironmentVariable("DOTNET_ENVIRONMENT") ?? "Production";
            return new ConfigurationBuilder()
                .SetBasePath(AppContext.BaseDirectory)
                .AddJsonFile("appsettings.json", optional: true)
                .AddJsonFile("appsettings." + env + ".json", optional: true)
                .AddEnvironmentVariables()
                .Build();
        });

        public static IConfiguration Configuration => _configuration.Value;

        public static Section AppSettings { get; } = new Section("AppSettings");
        public static Section ConnectionStrings { get; } = new Section("ConnectionStrings");

        public sealed class Section
        {
            private readonly string _name;
            internal Section(string name) { _name = name; }
            public string this[string key] => Configuration[_name + ":" + key];
        }
    }
}
"""

HTTPCONTEXT_SHIM = """// Generated by DevAtlas Migration Assistant: the phase 2 HttpContextShim on .NET 10. HttpContextAccessor keeps the current
// request in an AsyncLocal, so any instance sees it once Program.cs calls AddHttpContextAccessor().
namespace DevAtlas.Migration
{
    internal static class HttpContextShim
    {
        private static readonly Microsoft.AspNetCore.Http.HttpContextAccessor Accessor = new Microsoft.AspNetCore.Http.HttpContextAccessor();

        public static Microsoft.AspNetCore.Http.HttpContext Current => Accessor.HttpContext;
    }
}
"""


def appsettings_shim(old: str) -> str:
    """The phase 2 AppSettings class, re-pointed from ConfigurationManager to AppConfig."""
    return old.replace("System.Configuration.ConfigurationManager.AppSettings", "AppConfig.AppSettings").replace(
        "ConfigurationManager instead of", "AppConfig (appsettings.json) instead of").replace("public static class AppSettings", "internal static class AppSettings")


def program_worker(service_types: list[str], namespaces: list[str], name: str) -> str:
    L = ["// Generated by DevAtlas Migration Assistant: Windows service to .NET 10 Worker Service.", "using Microsoft.Extensions.DependencyInjection;",
         "using Microsoft.Extensions.Hosting;"] + [f"using {n};" for n in namespaces]
    L += ["", "var builder = Host.CreateApplicationBuilder(args);", f'builder.Services.AddWindowsService(o => o.ServiceName = "{name}");']
    L += [f"builder.Services.AddHostedService<DevAtlas.Migration.ServiceBaseAdapter<{t}>>();" for t in service_types]
    L += ["", "builder.Build().Run();", ""]
    return "\n".join(L)


# ------------------------------------------------------------------ 3.6 Razor

def parse_bundles(bundle_config: str) -> dict[str, list[str]]:
    cs = _strip_comments(bundle_config)
    out: dict[str, list[str]] = {}
    for m in re.finditer(r'new\s+(?:Script|Style)Bundle\s*\(\s*"([^"]+)"[^)]*\)((?:\s*\.Include(?:Directory)?\s*\([^)]*\))+)', cs):
        files = [f for inc in re.finditer(r"\.Include\s*\(([^)]*)\)", m.group(2)) for f in re.findall(r'"([^"]+)"', inc.group(1))]
        out[m.group(1).lower()] = files
    return out


def expand_bundle(patterns: list[str], wwwroot_files: list[str]) -> list[str]:
    """'~/Scripts/jquery-{version}.js' -> the matching files under wwwroot (non-minified, no -vsdoc/intellisense/slim)."""
    out = []
    lower = {f.lower(): f for f in wwwroot_files}
    for p in patterns:
        rel = p.lstrip("~/")
        rx = re.escape(rel).replace(r"\{version\}", r"\d+(?:\.\d+)*").replace(r"\*", r"[^/]*")
        hits = [f for low, f in lower.items() if re.fullmatch(rx, low, re.I)]
        hits = [h for h in hits if not re.search(r"(\.min\.|-vsdoc|intellisense|\.slim\.|\.map$)", h, re.I)] or hits
        if not hits and "*" not in rel and "{" not in rel:
            hits = [rel]   # keep the reference; the file may be added later
        out += [h for h in sorted(hits) if h not in out]
    return out


def convert_view(text: str, bundles: dict[str, list[str]], wwwroot_files: list[str]) -> tuple[str, list[str]]:
    notes = []

    def render(kind):
        def repl(m):
            names = re.findall(r'"([^"]+)"', m.group(1))
            tags = []
            for n in names:
                files = expand_bundle(bundles.get(n.lower(), [n]), wwwroot_files) if n.lower() in bundles else [n.lstrip("~/")]
                for f in files:
                    tags.append(f'<link rel="stylesheet" href="~/{f}" asp-append-version="true" />' if kind == "Styles" else f'<script src="~/{f}" asp-append-version="true"></script>')
            return "\n    ".join(tags)
        return repl
    new = re.sub(r"@Styles\.Render\(([^)]*)\)", render("Styles"), text)
    new = re.sub(r"@Scripts\.Render\(([^)]*)\)", render("Scripts"), new)
    new = re.sub(r"^\s*@model\s+System\.Web\.Mvc\.HandleErrorInfo\s*\r?\n", "", new, flags=re.M)
    new = re.sub(r"^\s*@using\s+System\.Web\.(Mvc|Optimization|Routing)[\w.]*\s*\r?\n", "", new, flags=re.M)
    new = new.replace("Request.IsAuthenticated", "User.Identity.IsAuthenticated")
    for rx, msg in ((r"@Html\.(Render)?Action\(", "child actions (Html.Action/RenderAction) are gone: turn them into view components"),
                    (r"^\s*@helper\b", "@helper is gone: turn it into a partial view, a tag helper or a local function"),
                    (r"@Html\.Partial\(", "Html.Partial works but blocks; prefer <partial name=\"...\" />"),
                    (r"\bServer\.MapPath\(", "Server.MapPath is gone: use IWebHostEnvironment.WebRootPath")):
        if re.search(rx, new, re.M):
            notes.append(msg)
    return new, notes


def view_imports(views_web_config: str | None, root_ns: str) -> str:
    nss = []
    if views_web_config:
        nss = [n for n in re.findall(r'<add\s+namespace="([^"]+)"', views_web_config) if not n.startswith("System.Web")]
    if root_ns and root_ns not in nss:
        nss.append(root_ns)
    lines = [f"@using {n}" for n in nss] + ["@addTagHelper *, Microsoft.AspNetCore.Mvc.TagHelpers", ""]
    return "\n".join(lines)


# ------------------------------------------------------------------ 3.1 scaffold one project

def _project_xml(sdk: str, tfm: str, props: dict, packages: list[tuple[str, str]], project_refs: list[str], hint_refs: list[tuple[str, str]],
                 framework_refs: list[str], extra: list[str], removes: list[str]) -> str:
    out = [f'<Project Sdk="{sdk}">', "", "  <PropertyGroup>", f"    <TargetFramework>{tfm}</TargetFramework>",
           "    <ImplicitUsings>disable</ImplicitUsings>", "    <Nullable>disable</Nullable>"]
    for k in ("RootNamespace", "AssemblyName", "OutputType", "LangVersion", "AllowUnsafeBlocks"):
        if props.get(k) and not (k == "OutputType" and props[k] == "Library") and not (k == "LangVersion"):
            out.append(f"    <{k}>{escape(props[k])}</{k}>")
    out += extra
    out += ["  </PropertyGroup>", ""]

    def group(lines):
        if lines:
            out.extend(["  <ItemGroup>"] + lines + ["  </ItemGroup>", ""])
    group([f"    <FrameworkReference Include={quoteattr(f)} />" for f in framework_refs])
    group([f"    <PackageReference Include={quoteattr(i)} Version={quoteattr(v)} />" for i, v in packages])
    group([f"    <ProjectReference Include={quoteattr(p)} />" for p in project_refs])
    group([f"    <Reference Include={quoteattr(n)}>\n      <HintPath>{escape(h)}</HintPath>\n    </Reference>" for n, h in hint_refs])
    group([f"    <Compile Remove={quoteattr(r)} />" for r in removes])
    out.append("</Project>")
    return "\n".join(out) + "\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def scaffold_project(base: Path, project_rel: str, kind: str, all_rel: set[str], converted: set[str]) -> dict:
    """Create src.net10/<project folder>/ for one project. `base` is the source root (in the branch). Returns a result dict."""
    old = base / project_rel
    pdir = old.parent
    prel = posixpath.dirname(project_rel)
    new_dir = base / OUT_DIR / prel
    notes: list[str] = []
    if kind in UNSUPPORTED_KINDS:
        return {"project": project_rel, "skipped": True, "notes": [f"{kind}: converted in {UNSUPPORTED_KINDS[kind]}, not here."], "files": []}
    files = []
    for dirpath, dirs, names in os.walk(pdir):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
        for n in names:
            full = os.path.join(dirpath, n)
            if os.path.islink(full):        # a link could point outside the repository; never copy through one
                continue
            files.append(os.path.relpath(full, pdir).replace("\\", "/"))
    text = old.read_text(encoding="utf-8-sig")
    info = read_project(text, files)
    pc = pdir / "packages.config"
    merge_packages_config(info, pc.read_text(encoding="utf-8-sig") if pc.is_file() else None)
    compile_set = {c.lower() for c in info["compile"]}
    sources, raw = {}, {}   # each source file is read once (large solutions: opening files dominates, more so under antivirus)
    for f in files:
        if f.lower().endswith(".cs") and f.lower() in compile_set:
            try:
                raw[f] = (pdir / f).read_bytes()
            except OSError:
                continue
            sources[f] = raw[f].decode("utf-8-sig", errors="replace")
    shape = classify(info, kind, sources)
    created: list[str] = []
    if new_dir.exists():
        shutil.rmtree(new_dir)

    made_dirs: set[Path] = set()

    def put(rel: str, content: str | bytes):
        dest = new_dir / rel
        if dest.parent not in made_dirs:
            dest.parent.mkdir(parents=True, exist_ok=True)
            made_dirs.add(dest.parent)
        if isinstance(content, bytes):
            dest.write_bytes(content)
        else:
            dest.write_text(content, encoding="utf-8", newline="\n")
        created.append(f"{OUT_DIR}/{prel}/{rel}".replace("//", "/").lstrip("/"))

    # source files (old code, unchanged here; the Roslyn rewriter edits them next)
    dropped = []
    webforms = kind == "Web Forms app" or any(f.lower().endswith((".aspx", ".master")) for f in files)
    code_behind = []
    for f in sorted(sources):
        low = f.lower()
        name = low.rsplit("/", 1)[-1]
        if webforms and low.endswith(CODE_BEHIND_EXT):
            code_behind.append(f)
            continue
        moved_di = low.startswith("app_start/") and re.search(r"DependencyResolver|\bUnityContainer\b", sources[f]) is not None
        if shape == "web" and (name in APP_START_DROP or name == "global.asax.cs" or moved_di or (low.startswith("app_start/") and name.startswith("startup"))):
            dropped.append(f)
            continue
        if name == "assemblyinfo.cs":
            dropped.append(f)
            continue
        put(f, raw[f])
    if dropped:
        notes.append("Moved into Program.cs or generated by the SDK, so not copied: " + ", ".join(dropped) + ".")
    if code_behind:
        notes.append(f"Web Forms: {len(code_behind)} code-behind file(s) not copied; the Razor Pages steps (5.2, 5.3) turn them into page models.")
    # phase 2 shims are swapped for their .NET 10 versions
    shims = {"httpcontext": any("HttpContextShim" in s or "HttpContext.Current" in s for s in sources.values()),
             "config": any("ConfigurationManager" in s or "AppSettings." in s for s in sources.values())}
    gen_dir = "DevAtlas.Migration"
    if shims["httpcontext"] and shape in ("web", "library"):
        put(f"{gen_dir}/HttpContextShim.cs", HTTPCONTEXT_SHIM)
    if shims["config"]:
        put(f"{gen_dir}/AppConfig.cs", APPCONFIG)
        old_settings = pdir / gen_dir / "AppSettings.cs"
        if old_settings.is_file():
            put(f"{gen_dir}/AppSettings.cs", appsettings_shim(old_settings.read_text(encoding="utf-8-sig")))

    packages, pkg_notes = map_packages(info["packages"], info["refs"], sources)
    notes += pkg_notes
    framework_refs: list[str] = []
    extra: list[str] = []
    sdk = "Microsoft.NET.Sdk"
    tfm = TFM
    facts: dict = {}
    config_file = next((pdir / n for n in ("Web.config", "web.config", "App.config", "app.config") if (pdir / n).is_file()), None)
    if config_file:
        data, cfg_notes, facts = config_to_json(config_file.read_text(encoding="utf-8-sig", errors="replace"))
        notes += cfg_notes
        if shape in ("web", "worker", "console"):
            put("appsettings.json", json.dumps(data, indent=2) + "\n")
            for t in sorted(pdir.glob(f"{config_file.stem}.*.config")):
                env = t.name.split(".")[1]
                env = {"debug": "Development", "release": "Production"}.get(env.lower(), env)
                values = transform_to_json(t.read_text(encoding="utf-8-sig", errors="replace"))
                if values:
                    put(f"appsettings.{env}.json", json.dumps(values, indent=2) + "\n")
                    notes.append(f"{t.name} became appsettings.{env}.json.")
            notes.append(f"{config_file.name} became appsettings.json.")
    namespaces = _namespaces(sources)
    removes: list[str] = []
    if shape == "web":
        sdk = "Microsoft.NET.Sdk.Web"
        app_start = {k.lower().rsplit("/", 1)[-1]: v for k, v in sources.items()}
        routes, rnotes = parse_routes(app_start.get("routeconfig.cs", ""))
        api_route = parse_api_route(app_start.get("webapiconfig.cs", ""))
        filters, fnotes = parse_filters(app_start.get("filterconfig.cs", ""))
        di_usings: set[str] = set()
        di, dinotes = parse_di(sources, di_usings)
        notes += rnotes + fnotes + dinotes
        bundles = parse_bundles(app_start.get("bundleconfig.cs", ""))
        has_views = any(f.lower().startswith("views/") and f.lower().endswith(".cshtml") for f in files)
        has_api = any(re.search(r":\s*ApiController\b", s) for s in sources.values())
        # static files -> wwwroot, same relative paths so "~/Content/site.css" still resolves
        www = []
        for f in files:
            low = f.lower()
            top = low.split("/", 1)[0]
            if (top in STATIC_DIRS and posixpath.splitext(low)[1] in STATIC_EXT) or low in ("favicon.ico", "robots.txt"):
                put(f"wwwroot/{f}", (pdir / f).read_bytes())
                www.append(f)
        if www:
            notes.append(f"{len(www)} static files copied to wwwroot/ (same paths).")
        # views
        view_notes: dict[str, list[str]] = {}
        for f in files:
            low = f.lower()
            if (low.startswith("views/") or low.startswith("areas/")) and low.endswith(".cshtml"):
                new, vn = convert_view((pdir / f).read_text(encoding="utf-8-sig", errors="replace"), bundles, www)
                put(f, new)
                for n in vn:
                    view_notes.setdefault(n, []).append(f)
        for n, fs in view_notes.items():
            notes.append(f"Views: {n} ({', '.join(fs[:5])}{'...' if len(fs) > 5 else ''}).")
        if has_views:
            vw = pdir / "Views" / "Web.config"
            if not vw.is_file():
                vw = pdir / "Views" / "web.config"
            put("Views/_ViewImports.cshtml", view_imports(vw.read_text(encoding="utf-8-sig") if vw.is_file() else None, info["props"].get("RootNamespace", "")))
            put(f"{gen_dir}/DevAtlasErrorController.cs", ERROR_CONTROLLER)
        if any(f.lower().startswith("areas/") for f in files):
            routes.insert(0, {"name": "areas", "pattern": "{area:exists}/{controller=Home}/{action=Index}/{id?}", "defaults": [], "constraints": None})
            notes.append("Areas: add [Area(\"Name\")] to the controllers under Areas/ (ASP.NET Core needs it).")
        if facts.get("auth") == "windows":
            packages.append(("Microsoft.AspNetCore.Authentication.Negotiate", EXT_VERSION))
        controllers = has_views or has_api or any(re.search(r":\s*(?:System\.Web\.Mvc\.)?Controller\b", s) for s in sources.values())
        page_namespaces = set(namespaces) - set(_namespaces({f: s for f, s in sources.items() if f not in code_behind}))
        put("Program.cs", program_web(info["props"].get("AssemblyName", "App"), routes, api_route, filters, di, facts, has_views, has_api,
                                      sorted((set([n for n in namespaces if not n.endswith(".App_Start")][:12]) | di_usings) - page_namespaces), shims,
                                      pages=webforms, controllers=controllers))
        if facts.get("session"):
            notes.append("Session is on: ASP.NET Core session stores strings and bytes only; objects need serialising (see TODOs).")
    elif shape == "worker":
        sdk = "Microsoft.NET.Sdk.Worker"
        types = []
        for s in sources.values():
            ns = re.search(r"^\s*namespace\s+([\w.]+)", s, re.M)
            for m in re.finditer(r"class\s+(\w+)\s*:\s*(?:System\.ServiceProcess\.)?ServiceBase\b", s):
                types.append(f"{ns.group(1)}.{m.group(1)}" if ns else m.group(1))
        packages += [("Microsoft.Extensions.Hosting.WindowsServices", EXT_VERSION)]
        if not any(p[0] == "System.ServiceProcess.ServiceController" for p in packages):
            packages.append(("System.ServiceProcess.ServiceController", EXT_VERSION))
        # the old entry point (ServiceBase.Run in Main) is replaced by the generated Program.cs
        for f in list(sources):
            if re.search(r"static\s+void\s+Main\s*\(", sources[f]) and "ServiceBase.Run" in sources[f]:
                if f.lower() != "program.cs":
                    removes.append(f)
                notes.append(f"{f}: its Main (ServiceBase.Run) is replaced by the generated Program.cs.")
        put(f"{gen_dir}/ServiceBaseAdapter.cs", WORKER_ADAPTER)
        put("Program.cs", program_worker(types, [], info["props"].get("AssemblyName", "Service")))
        notes.append(f"Windows service: runs as a Worker Service with UseWindowsService ({', '.join(types) or 'no ServiceBase class found'}).")
    elif shape == "desktop":
        tfm = TFM + "-windows"
        sdk = "Microsoft.NET.Sdk"
        extra.append("    <UseWindowsForms>true</UseWindowsForms>" if "system.windows.forms" in {r.lower() for r in info["refs"]} else "    <UseWPF>true</UseWPF>")
    else:   # library / console
        refs = {r.lower() for r in info["refs"]}
        if refs & {"system.web.mvc", "system.web.http", "system.web"} or any(p[0].lower().startswith(("microsoft.aspnet.mvc", "microsoft.aspnet.webapi")) for p in info["packages"]):
            framework_refs.append("Microsoft.AspNetCore.App")
            notes.append("Uses ASP.NET types: references the ASP.NET Core shared framework.")
    if shims["config"] or shape in ("web", "worker"):
        pass   # Microsoft.Extensions.Configuration comes with the Web/Worker SDK
    if shims["config"] and shape not in ("web", "worker"):
        packages += [("Microsoft.Extensions.Configuration.Json", EXT_VERSION), ("Microsoft.Extensions.Configuration.EnvironmentVariables", EXT_VERSION)]
    if shims["httpcontext"] and shape == "library" and "Microsoft.AspNetCore.App" not in framework_refs:
        framework_refs.append("Microsoft.AspNetCore.App")
    # project references: same layout under src.net10, so converted ones keep their relative path
    prefs = []
    for ref in info["project_refs"]:
        target = posixpath.normpath(posixpath.join(prel, ref.replace("\\", "/")))
        if target in converted:
            prefs.append(ref)
        else:
            depth = len([p for p in (OUT_DIR + "/" + prel).split("/") if p])
            prefs.append(("../" * depth + target).replace("/", "\\"))
            notes.append(f"References {target}, which is not converted in this run: the .NET 10 project points at the old one.")
    hint = [(n, os.path.relpath(pdir / h, new_dir).replace("\\", "/")) for n, h in info["hint_refs"]]
    if hint:
        notes.append(f"{len(hint)} DLL reference(s) kept by path; .NET Framework DLLs may not load on .NET 10: {', '.join(n for n, _ in hint)}.")
    xml = _project_xml(sdk, tfm, info["props"], packages, prefs, hint, framework_refs, extra, removes)
    name = posixpath.basename(project_rel)
    put(name, xml)
    lines = sum(len(sources[f].splitlines()) for f in sources)
    return {"project": project_rel, "new_project": f"{OUT_DIR}/{project_rel}", "shape": shape, "sdk": sdk, "files": created, "notes": notes,
            "lines": lines, "skipped": False}


def scaffold(base: Path, projects: list[dict]) -> list[dict]:
    """projects: [{path, kind}] relative to `base`. Creates src.net10/ next to the old projects."""
    converted = {p["path"] for p in projects if p.get("kind") not in UNSUPPORTED_KINDS}
    all_rel = {p["path"] for p in projects}
    todo = [p for p in projects if (base / p["path"]).is_file()]
    # Projects are independent and the work is mostly opening files, which antivirus scanning makes slow on Windows:
    # a few at a time overlaps that wait. Results keep the input order.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(todo)))) as pool:
        return list(pool.map(lambda p: scaffold_project(base, p["path"], p.get("kind", ""), all_rel, converted), todo))


def build_targets(results: list[dict]) -> list[str]:
    """New projects nobody else in the run references (building them builds the rest)."""
    made = [r for r in results if not r.get("skipped")]
    referenced = set()
    for r in made:
        prel = posixpath.dirname(r["project"])
        try:
            xml = Path(r["_base"], r["new_project"]).read_text(encoding="utf-8") if r.get("_base") else ""
        except OSError:
            xml = ""
        for m in re.finditer(r'<ProjectReference Include="([^"]+)"', xml):
            referenced.add(posixpath.normpath(posixpath.join(OUT_DIR, prel, m.group(1).replace("\\", "/"))))
    return [r["new_project"] for r in made if r["new_project"] not in referenced] or [r["new_project"] for r in made]
