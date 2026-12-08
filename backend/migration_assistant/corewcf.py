"""Migration assistant phase 6.1: a WCF service onto CoreWCF on .NET 10, keeping its contracts and addresses.

For each WCF service project (kind `WCF service`) this writes `src.net10/<project folder>/`:
- the service's C# files, with `System.ServiceModel` namespaces swapped for CoreWCF's (contracts, data contracts and
  service classes are otherwise unchanged, so the WSDL, SOAP actions and message shapes stay the same);
- `Program.cs` hosting each service at its old address: the `.svc` path for IIS-hosted services, the base address for
  self-hosted ones; endpoints, bindings and behaviours come from `<system.serviceModel>` in Web.config/App.config (or
  WCF's default basicHttpBinding endpoint when there is no configuration);
- a project file with the CoreWCF packages the bindings need, appsettings.json, and COREWCF.md listing each endpoint
  and everything that needs a person (unsupported bindings, message security, behaviours not carried over).

Binding mapping: basicHttp(s) -> BasicHttpBinding, ws(2007)Http -> WSHttpBinding, netTcp -> NetTcpBinding, webHttp ->
WebHttpBinding (AddServiceWebEndpoint), netNamedPipe -> NetNamedPipeBinding (Windows), mex -> CoreWCF metadata.
wsDualHttp, netMsmq, msmqIntegration, netPeerTcp, wsFederationHttp, netHttp(s) and customBinding are flagged and left out.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from . import net10

CORE_WCF_VERSION = "1.9.2"
REPORT = "COREWCF.md"
HTTP_BINDINGS = {"basichttpbinding": "BasicHttpBinding", "basichttpsbinding": "BasicHttpBinding", "wshttpbinding": "WSHttpBinding",
                 "ws2007httpbinding": "WSHttpBinding", "webhttpbinding": "WebHttpBinding"}
OTHER_BINDINGS = {"nettcpbinding": "NetTcpBinding", "netnamedpipebinding": "NetNamedPipeBinding"}
UNSUPPORTED = {
    "wsdualhttpbinding": "duplex over HTTP has no CoreWCF equivalent; move the callbacks to netTcpBinding (duplex works there) or to SignalR/gRPC streaming",
    "netmsmqbinding": "MSMQ queues: CoreWCF.MSMQ exists but works differently (a manual port); or move to a modern queue",
    "msmqintegrationbinding": "MSMQ integration is not supported",
    "netpeertcpbinding": "peer-to-peer is not supported",
    "wsfederationhttpbinding": "WS-Federation is not supported; use ASP.NET Core authentication in front of the service",
    "ws2007federationhttpbinding": "WS-Federation is not supported; use ASP.NET Core authentication in front of the service",
    "nethttpbinding": "WebSocket transport (netHttpBinding) is not supported",
    "nethttpsbinding": "WebSocket transport (netHttpsBinding) is not supported",
    "custombinding": "custom bindings are rebuilt by hand from CoreWCF's binding elements",
}
MEX = {"mexhttpbinding", "mexhttpsbinding", "mextcpbinding", "mexnamedpipebinding"}
SCHEME = {"BasicHttpBinding": "http", "WSHttpBinding": "http", "WebHttpBinding": "http", "NetTcpBinding": "net.tcp", "NetNamedPipeBinding": "net.pipe"}
PACKAGE = {"BasicHttpBinding": "CoreWCF.Http", "WSHttpBinding": "CoreWCF.Http", "WebHttpBinding": "CoreWCF.WebHttp", "NetTcpBinding": "CoreWCF.NetTcp",
           "NetNamedPipeBinding": "CoreWCF.NetNamedPipe"}
USINGS = [(r"System\.ServiceModel\.Web\b", "CoreWCF.Web"), (r"System\.ServiceModel\.Description\b", "CoreWCF.Description"),
          (r"System\.ServiceModel\.Channels\b", "CoreWCF.Channels"), (r"System\.ServiceModel\.Dispatcher\b", "CoreWCF.Dispatcher"),
          (r"System\.ServiceModel\b", "CoreWCF")]
SECURITY = {"none": "None", "transport": "Transport", "message": "Message", "transportwithmessagecredential": "TransportWithMessageCredential",
            "transportcredentialonly": "TransportCredentialOnly"}
SIZE_PROPS = {"maxreceivedmessagesize": "MaxReceivedMessageSize", "maxbuffersize": "MaxBufferSize", "maxbufferpoolsize": "MaxBufferPoolSize"}
TIME_PROPS = {"opentimeout": "OpenTimeout", "closetimeout": "CloseTimeout", "sendtimeout": "SendTimeout", "receivetimeout": "ReceiveTimeout"}
QUOTAS = {"maxstringcontentlength": "MaxStringContentLength", "maxarraylength": "MaxArrayLength", "maxdepth": "MaxDepth",
          "maxbytesperread": "MaxBytesPerRead", "maxnametablecharcount": "MaxNameTableCharCount"}


# ------------------------------------------------------------------ reading the old service

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(el, *names):
    for n in names:
        el = next((c for c in (el if el is not None else []) if _local(c.tag) == n), None)
    return el


def _children(el, name):
    return [c for c in (el if el is not None else []) if _local(c.tag) == name]


def read_service_model(config_text: str | None) -> dict:
    """<system.serviceModel> -> {services, bindings, service_behaviors, endpoint_behaviors, protocol_mapping, notes}."""
    out = {"services": [], "bindings": {}, "service_behaviors": {}, "endpoint_behaviors": {}, "notes": []}
    if not config_text:
        return out
    try:
        root = ET.fromstring(config_text)
    except ET.ParseError as e:
        out["notes"].append(f"The configuration file is not valid XML ({e}); services get WCF's default endpoint.")
        return out
    sm = _find(root, "system.serviceModel")
    if sm is None:
        return out
    for svc in _children(_find(sm, "services"), "service"):
        host = _find(svc, "host", "baseAddresses")
        out["services"].append({
            "name": svc.get("name", ""), "behavior": svc.get("behaviorConfiguration", ""),
            "base_addresses": [a.get("baseAddress", "") for a in _children(host, "add")],
            "endpoints": [{"address": e.get("address", ""), "binding": e.get("binding", ""), "binding_config": e.get("bindingConfiguration", ""),
                           "contract": e.get("contract", ""), "behavior": e.get("behaviorConfiguration", ""), "name": e.get("name", "")}
                          for e in _children(svc, "endpoint")]})
    for kind in (list(_b) if (_b := _find(sm, "bindings")) is not None else []):
        for b in _children(kind, "binding"):
            sec = _find(b, "security")
            quotas = _find(b, "readerQuotas")
            out["bindings"][(_local(kind.tag).lower(), b.get("name", ""))] = {
                "attrs": {k.lower(): v for k, v in b.attrib.items()},
                "security": (sec.get("mode") if sec is not None else None),
                "transport_client": (_find(sec, "transport").get("clientCredentialType") if sec is not None and _find(sec, "transport") is not None else None),
                "message_client": (_find(sec, "message").get("clientCredentialType") if sec is not None and _find(sec, "message") is not None else None),
                "quotas": {k.lower(): v for k, v in (quotas.attrib.items() if quotas is not None else [])}}
    beh = _find(sm, "behaviors")
    for b in _children(_find(beh, "serviceBehaviors"), "behavior"):
        out["service_behaviors"][b.get("name", "")] = {_local(c.tag): {k: v for k, v in c.attrib.items()} for c in b}
    for b in _children(_find(beh, "endpointBehaviors"), "behavior"):
        out["endpoint_behaviors"][b.get("name", "")] = {_local(c.tag): {k: v for k, v in c.attrib.items()} for c in b}
    if _find(sm, "protocolMapping") is not None:
        out["notes"].append("protocolMapping changes WCF's default endpoints; check the generated defaults (basicHttpBinding).")
    if _find(sm, "serviceHostingEnvironment") is not None and (_find(sm, "serviceHostingEnvironment").get("aspNetCompatibilityEnabled", "").lower() == "true"):
        out["notes"].append("aspNetCompatibilityEnabled was on: code using HttpContext.Current in operations needs IHttpContextAccessor now.")
    for name in ("client", "diagnostics", "extensions", "routing", "standardEndpoints"):
        if _find(sm, name) is not None:
            out["notes"].append(f"<{name}> in system.serviceModel is not carried over; see {REPORT}.")
    return out


def read_svc(text: str) -> dict:
    m = re.search(r"<%@\s*ServiceHost\b([^%]*)%>", text, re.I)
    attrs = dict((k.lower(), v) for k, v in re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1))) if m else {}
    return {"service": attrs.get("service", ""), "factory": attrs.get("factory", ""), "code_behind": attrs.get("codebehind", "")}


COMMENT_OR_STRING = re.compile(r'@"(?:""|[^"])*"|"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)


def _strip_comments(text: str) -> str:
    """Comments out, strings kept ("http://..." is not a comment)."""
    return COMMENT_OR_STRING.sub(lambda m: m.group(0) if m.group(0).startswith(('"', '@"')) else "", text)


def read_types(sources: dict[str, str]) -> dict:
    """Service contracts and the classes that implement them: {contracts: {full: {name, web}}, classes: {full: [base names]}}."""
    contracts, classes = {}, {}
    for text in sources.values():
        clean = _strip_comments(text)
        ns_m = re.search(r"^\s*namespace\s+([\w.]+)", clean, re.M)
        ns = ns_m.group(1) if ns_m else ""
        for m in re.finditer(r"((?:\[[^\]]*\]\s*)*)(?:public\s+|internal\s+)?(?:partial\s+)?interface\s+(\w+)", clean):
            if re.search(r"\bServiceContract\b", m.group(1)):
                body = clean[m.end():m.end() + 20000]
                contracts[f"{ns}.{m.group(2)}" if ns else m.group(2)] = {"name": m.group(2), "web": bool(re.search(r"\[\s*Web(Get|Invoke)\b", body))}
        for m in re.finditer(r"(?:public\s+|internal\s+)?(?:sealed\s+|partial\s+)*class\s+(\w+)\s*:\s*([\w.,\s<>]+?)\s*(?:\{|where\b)", clean):
            classes[f"{ns}.{m.group(1)}" if ns else m.group(1)] = [b.strip().rsplit(".", 1)[-1] for b in m.group(2).split(",")]
    return {"contracts": contracts, "classes": classes}


def _full(name: str, known) -> str | None:
    if name in known:
        return name
    short = name.rsplit(".", 1)[-1]
    hits = [k for k in known if k.rsplit(".", 1)[-1] == short]
    return hits[0] if len(hits) == 1 else None


# ------------------------------------------------------------------ the new service

def rewrite_source(text: str) -> tuple[str, list[str]]:
    notes = []
    out = text
    if re.search(r"\bAspNetCompatibilityRequirements\b", out):
        out = re.sub(r"\[\s*AspNetCompatibilityRequirements\s*\([^\]]*\)\s*\]\s*\n?", "", out)
        notes.append("[AspNetCompatibilityRequirements] removed (no ASP.NET compatibility mode in CoreWCF)")
    out = re.sub(r"^\s*using\s+System\.ServiceModel\.Activation\s*;\s*\n", "", out, flags=re.M)
    for rx, new in USINGS:
        out = re.sub(rx, new, out)
    if "HttpContext.Current" in out:
        notes.append("HttpContext.Current is used: inject IHttpContextAccessor (or use the phase 2 HttpContextShim)")
    if re.search(r"\bWebOperationContext\b", out):
        notes.append("WebOperationContext is used: check it under CoreWCF.Web")
    return out, notes


def _cs(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _timespan(v: str) -> str | None:
    m = re.fullmatch(r"\s*(?:(\d+)\.)?(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d+))?\s*", v or "")
    if not m:
        return None
    d, h, mi, s, frac = m.groups()
    return f"new TimeSpan({int(d or 0)}, {int(h)}, {int(mi)}, {int(s)}{', ' + str(int((frac + '000')[:3])) if frac else ''})"


def security_mode(kind: str, cfg: dict | None) -> str:
    mode = ((cfg or {}).get("security") or "").lower()
    if not mode:
        mode = {"basichttpsbinding": "transport", "wshttpbinding": "message", "ws2007httpbinding": "message",   # WCF's defaults
                "nettcpbinding": "transport", "netnamedpipebinding": "transport"}.get(kind, "none")
    return mode


def binding_code(kind: str, cfg: dict | None, cls: str, flags: list[str], where: str) -> tuple[str, list[str]]:
    """-> (method body lines building the binding, notes)."""
    cfg = cfg or {"attrs": {}, "security": None, "quotas": {}}
    mode = security_mode(kind, cfg)
    lines = []
    if cls == "BasicHttpBinding":
        sm = SECURITY.get(mode or "none", "None")
        lines.append(f"var b = new BasicHttpBinding(BasicHttpSecurityMode.{sm});")
    elif cls in ("WSHttpBinding", "NetTcpBinding"):
        sm = SECURITY.get(mode, "None") if mode != "transportcredentialonly" else "Transport"
        lines.append(f"var b = new {cls}(SecurityMode.{sm});")
    elif cls == "NetNamedPipeBinding":
        lines.append("var b = new NetNamedPipeBinding(NetNamedPipeSecurityMode." + ("None" if mode == "none" else "Transport") + ");")
    else:   # WebHttpBinding
        lines.append("var b = new WebHttpBinding(WebHttpSecurityMode." + ("Transport" if mode == "transport" else "None") + ");")
    if cfg.get("transport_client") and cfg["transport_client"].lower() not in ("none",):
        flags.append(f"{where}: transport client credential type {cfg['transport_client']}: set up the matching ASP.NET Core authentication (Negotiate, certificate) and check it.")
    if cfg.get("message_client") and mode == "message":
        lines.append(f"// TODO(DevAtlas): message client credential type was {cfg['message_client']}")
    for k, prop in SIZE_PROPS.items():
        v = cfg["attrs"].get(k)
        if v and v.isdigit() and not (prop == "MaxBufferPoolSize" and cls == "WebHttpBinding"):
            lines.append(f"b.{prop} = {v};")
    for k, prop in TIME_PROPS.items():
        t = _timespan(cfg["attrs"].get(k, ""))
        if t:
            lines.append(f"b.{prop} = {t};")
    if cfg["attrs"].get("transfermode", "").lower().startswith("streamed") and cls in ("BasicHttpBinding", "NetTcpBinding", "WebHttpBinding"):
        lines.append(f"b.TransferMode = TransferMode.{cfg['attrs']['transfermode']};")
    if cfg["attrs"].get("messageencoding", "").lower() == "mtom":
        if cls == "BasicHttpBinding":
            lines.append("b.MessageEncoding = WSMessageEncoding.Mtom;")
        flags.append(f"{where}: MTOM encoding; check large attachments with an existing client.")
    for k, prop in QUOTAS.items():
        v = cfg["quotas"].get(k)
        if v and v.isdigit():
            lines.append(f"b.ReaderQuotas.{prop} = {v};")
    lines.append("return b;")
    return "\n".join(lines), []


def _address(addr: str, scheme: str, svc_path: str | None, bases: list[str]) -> tuple[str, int | None, list[str]]:
    """-> (path, port or None, notes). Relative addresses resolve against the .svc path or a base address of the same scheme."""
    notes = []
    if re.match(r"^[a-z.]+://", addr or "", re.I):
        u = urlsplit(addr)
        if u.hostname not in ("localhost", "127.0.0.1", "0.0.0.0", "+", "*") and u.hostname:
            notes.append(f"{addr}: host {u.hostname} is not kept; the service listens on the configured URLs.")
        return u.path or "/", u.port, notes
    base_path, port = None, None
    if svc_path:
        base_path = "/" + svc_path.lstrip("/")
    else:
        same = [b for b in bases if b.lower().startswith(scheme + "://")]
        if same:
            u = urlsplit(same[0])
            base_path, port = u.path or "/", u.port
        elif bases:
            notes.append(f"No {scheme} base address for a relative address; using /.")
    base_path = (base_path or "/").rstrip("/")
    rel = (addr or "").strip("/")
    return (base_path + ("/" + rel if rel else "")) or "/", port, notes


def plan_service(pdir: Path, files: list[str], sources: dict[str, str], config_text: str | None) -> dict:
    """What the new host must do: {services: [...], bindings: {method: (cls, body)}, packages, ports, http_ports, metadata, web, flags, notes}."""
    sm = read_service_model(config_text)
    types = read_types(sources)
    flags: list[str] = []
    notes: list[str] = list(sm["notes"])
    svc_files = {}
    for f in files:
        if f.lower().endswith(".svc"):
            info = read_svc((pdir / f).read_text(encoding="utf-8-sig", errors="replace"))
            if info["factory"]:
                flags.append(f"{f}: uses the service host factory {info['factory']}; move what it does into Program.cs.")
            if info["service"]:
                svc_files[info["service"]] = f
    configured = {s["name"]: s for s in sm["services"]}
    names = list(dict.fromkeys(list(configured) + list(svc_files)))
    services, bindings, packages = [], {}, {"CoreWCF.Primitives", "CoreWCF.Http"}
    ports, http_ports, metadata, web, pipes = set(), set(), False, False, False
    for name in names:
        impl = _full(name, types["classes"]) or name
        if not _full(name, types["classes"]):
            flags.append(f"Service {name}: no class with that name in the project's sources; the generated host refers to it anyway.")
        svc_path = svc_files.get(name) or next((v for k, v in svc_files.items() if k.rsplit(".", 1)[-1] == name.rsplit(".", 1)[-1]), None)
        cfg = configured.get(name) or next((s for k, s in configured.items() if k.rsplit(".", 1)[-1] == name.rsplit(".", 1)[-1]), None)
        behavior = sm["service_behaviors"].get((cfg or {}).get("behavior", "")) or sm["service_behaviors"].get("", {})
        svc = {"name": name, "class": impl, "svc": svc_path, "endpoints": [], "debug": False, "behaviors_left": []}
        for bname, battrs in behavior.items():
            if bname == "serviceMetadata":
                if battrs.get("httpGetEnabled", "").lower() == "true" or battrs.get("httpsGetEnabled", "").lower() == "true":
                    metadata = True
            elif bname == "serviceDebug":
                svc["debug"] = battrs.get("includeExceptionDetailInFaults", "").lower() == "true"
            else:
                svc["behaviors_left"].append(bname)
        if svc["behaviors_left"]:
            flags.append(f"Service {name}: behaviours not carried over: {', '.join(svc['behaviors_left'])} (set them up in Program.cs or ASP.NET Core).")
        endpoints = (cfg or {}).get("endpoints") or []
        if not endpoints:
            contracts = [c for c, info in types["contracts"].items() if info["name"] in types["classes"].get(impl, [])]
            if not contracts:
                flags.append(f"Service {name}: no endpoints configured and no [ServiceContract] interface found on {impl}.")
            endpoints = [{"address": "", "binding": "basicHttpBinding", "binding_config": "", "contract": c, "behavior": "", "name": "", "default": True}
                         for c in contracts]
            if contracts:
                notes.append(f"Service {name}: no endpoints in the configuration, so WCF's default (basicHttpBinding at the service address) is kept.")
        for ep in endpoints:
            kind = ep["binding"].lower()
            where = f"{name} endpoint '{ep['address'] or '(service address)'}' ({ep['binding']})"
            if kind in MEX or ep["contract"] in ("IMetadataExchange",):
                metadata = True
                continue
            if kind in UNSUPPORTED or kind not in HTTP_BINDINGS | OTHER_BINDINGS:
                flags.append(f"{where}: left out: {UNSUPPORTED.get(kind, 'binding not known to the converter')}. Its clients cannot connect until this is decided.")
                svc["endpoints"].append({**ep, "supported": False, "reason": UNSUPPORTED.get(kind, "unknown binding")})
                continue
            cls = (HTTP_BINDINGS | OTHER_BINDINGS)[kind]
            bcfg = sm["bindings"].get((kind, ep["binding_config"]))
            if security_mode(kind, bcfg) == "message":
                reason = ("Message security" + (" (wsHttpBinding's default)" if not (bcfg or {}).get("security") else "")
                          + " is not supported by CoreWCF (the host would fail at start-up); use TransportWithMessageCredential over HTTPS, "
                            "or Transport, and change the clients' binding to match")
                flags.append(f"{where}: left out: {reason}.")
                svc["endpoints"].append({**ep, "supported": False, "reason": reason})
                continue
            contract = _full(ep["contract"], types["contracts"]) or ep["contract"]
            if not _full(ep["contract"], types["contracts"]):
                flags.append(f"{where}: contract {ep['contract']} is not a [ServiceContract] in this project (shared assembly?); check the using in Program.cs.")
            key = re.sub(r"\W", "_", f"{ep['binding']}_{ep['binding_config'] or 'default'}")
            if key not in bindings:
                body, _ = binding_code(kind, bcfg, cls, flags, where)
                bindings[key] = (cls, body)
            path, port, anotes = _address(ep["address"], SCHEME[cls], svc_path, (cfg or {}).get("base_addresses") or [])
            notes += [f"{where}: {n}" for n in anotes]
            if cls == "NetTcpBinding":
                ports.add(port or 808)
            elif cls == "NetNamedPipeBinding":
                pipes = True
                flags.append(f"{where}: named pipes work on Windows only.")
            elif port:
                http_ports.add(port)
            if cls == "WebHttpBinding":
                web = True
                ebeh = sm["endpoint_behaviors"].get(ep.get("behavior", ""), {})
                extra = [b for b in ebeh if b != "webHttp"]
                if extra:
                    flags.append(f"{where}: endpoint behaviours not carried over: {', '.join(extra)}.")
            elif ep.get("behavior"):
                flags.append(f"{where}: endpoint behaviour '{ep['behavior']}' not carried over.")
            packages.add(PACKAGE[cls])
            svc["endpoints"].append({**ep, "supported": True, "class": cls, "binding_method": key, "contract_full": contract, "path": path,
                                     "port": port if cls != "NetTcpBinding" else (port or 808), "scheme": SCHEME[cls]})
        if cfg and cfg.get("base_addresses"):
            for b in cfg["base_addresses"]:
                u = urlsplit(b)
                if u.scheme.startswith("http") and u.port:
                    http_ports.add(u.port)
                if u.scheme == "net.tcp":
                    ports.add(u.port or 808)
        services.append(svc)
    if not services:
        flags.append("No WCF service found (no .svc file and no <service> in the configuration).")
    if len(ports) > 1:
        flags.append(f"net.tcp endpoints use several ports ({', '.join(map(str, sorted(ports)))}); CoreWCF listens on one per UseNetTcp call, all are added.")
    return {"services": services, "bindings": bindings, "packages": sorted(packages), "ports": sorted(ports), "http_ports": sorted(http_ports),
            "metadata": metadata, "web": web, "pipes": pipes, "flags": flags, "notes": notes, "contracts": types["contracts"]}


def program_cs(plan: dict, namespaces: list[str], name: str) -> str:
    L = [f"// Generated by DevAtlas Migration Assistant (phase 6.1): {name} on CoreWCF. Contracts and addresses are kept, so existing clients",
         "// keep working; see COREWCF.md for what needs a person.",
         "using System;", "using System.Net;", "using Microsoft.AspNetCore.Builder;", "using Microsoft.AspNetCore.Hosting;", "using Microsoft.Extensions.Configuration;", "using Microsoft.Extensions.DependencyInjection;",
         "using CoreWCF;", "using CoreWCF.Channels;", "using CoreWCF.Configuration;", "using CoreWCF.Description;"]
    L += [f"using {n};" for n in namespaces]
    L += ["", "var builder = WebApplication.CreateBuilder(args);"]
    if plan["ports"]:
        L += ["// With net.tcp on, Kestrel ignores Urls, so the HTTP endpoints are listened on explicitly (Urls / ASPNETCORE_URLS, as before).",
              "var httpUrls = (builder.Configuration[\"urls\"] ?? \"http://localhost:5000\").Split(';', StringSplitOptions.RemoveEmptyEntries);",
              "builder.WebHost.ConfigureKestrel(k =>", "{", "    foreach (var url in httpUrls)", "    {",
              '        var uri = new Uri(url.Replace("://*", "://0.0.0.0").Replace("://+", "://0.0.0.0"));',
              '        Action<Microsoft.AspNetCore.Server.Kestrel.Core.ListenOptions> https = o => { if (uri.Scheme == "https") o.UseHttps(); };',
              '        if (uri.Host == "localhost") k.ListenLocalhost(uri.Port, https);',
              "        else k.Listen(IPAddress.Parse(uri.Host), uri.Port, https);", "    }", "});"]
    for i, port in enumerate(plan["ports"]):
        L.append(f'builder.WebHost.UseNetTcp(builder.Configuration.GetValue("DevAtlas:NetTcpPort{"" if i == 0 else i + 1}", {port})); // net.tcp endpoints')
    if plan["pipes"]:
        L.append("builder.WebHost.UseNetNamedPipe(o => { }); // net.pipe endpoints (Windows)")
    if plan["http_ports"]:
        L.append(f"// The old service listened on port(s) {', '.join(map(str, plan['http_ports']))}: set Urls in appsettings.json (done) or ASPNETCORE_URLS.")
    L += ["builder.Services.AddServiceModelServices();"]
    if plan["metadata"]:
        L += ["builder.Services.AddServiceModelMetadata(); // WSDL at ?wsdl, as before",
              "builder.Services.AddSingleton<IServiceBehavior, UseRequestHeadersForMetadataAddressBehavior>();"]
    if plan["web"]:
        L.append("builder.Services.AddServiceModelWebServices(); // webHttpBinding endpoints")
    L += ["", "var app = builder.Build();", "", "app.UseServiceModel(sb =>", "{"]
    for s in plan["services"]:
        body = []
        if s["debug"]:
            body.append("o.DebugBehavior.IncludeExceptionDetailInFaults = true;")
        if plan["ports"] and any(ep["supported"] and ep["scheme"] == "http" for ep in s["endpoints"]):
            body.append("foreach (var url in httpUrls) o.BaseAddresses.Add(new Uri(url.Replace(\"://*\", \"://localhost\").Replace(\"://+\", \"://localhost\")));"
)
        opts = "o => { " + " ".join(body) + " }" if body else ""
        why = ([f"was {s['svc']}"] if s["svc"] else []) + (["base addresses given because net.tcp starts before Kestrel reports its own"] if "BaseAddresses" in opts else [])
        L.append(f"    sb.AddService<{s['class']}>({opts});" + (" // " + "; ".join(why) if why else ""))
        for ep in s["endpoints"]:
            if not ep["supported"]:
                L.append(f"    // TODO(DevAtlas): endpoint '{ep['address']}' ({ep['binding']}, {ep['contract']}) left out: {ep['reason']}.")
                continue
            add = "AddServiceWebEndpoint" if ep["class"] == "WebHttpBinding" else "AddServiceEndpoint"
            L.append(f"    sb.{add}<{s['class']}, {ep['contract_full']}>(Bindings.{ep['binding_method']}(), {_cs(ep['path'])});")
    L.append("});")
    if plan["metadata"]:
        L += ["", "var metadata = app.Services.GetRequiredService<ServiceMetadataBehavior>();", "metadata.HttpGetEnabled = true;"]
    L += ["", "app.Run();", "", "static class Bindings", "{"]
    for key, (cls, body) in sorted(plan["bindings"].items()):
        L.append(f"    public static {cls} {key}()")
        L.append("    {")
        L += [f"        {x}" for x in body.splitlines()]
        L.append("    }")
    L.append("}")
    return "\n".join(L) + "\n"


def report_md(project: str, plan: dict, notes: list[str]) -> str:
    L = [f"# {project} on CoreWCF", "", "Generated by DevAtlas Migration Assistant (phase 6.1). Each endpoint keeps its address, binding and contract, "
         "so existing clients can connect without changes, except where marked.", "", "| Service | Address | Binding | Contract | Status |", "|---|---|---|---|---|"]
    for s in plan["services"]:
        for ep in s["endpoints"]:
            where = ep.get("path") or ep["address"] or "(service address)"
            if ep.get("scheme") == "net.tcp":
                where = f"net.tcp :{ep['port']}{ep['path']}"
            L.append(f"| {s['class']} | `{where}` | {ep['binding']}{' (WCF default)' if ep.get('default') else ''} | {ep['contract']} | "
                     f"{'kept' if ep['supported'] else '**left out**: ' + ep['reason']} |")
    if plan["metadata"]:
        L += ["", "Metadata (WSDL) is served at `?wsdl`, as before."]
    if plan["flags"]:
        L += ["", "## Needs a person", ""] + [f"- {f}" for f in plan["flags"]]
    if notes:
        L += ["", "## Notes", ""] + [f"- {n}" for n in notes]
    return "\n".join(L) + "\n"


def convert_project(base: Path, project_rel: str, converted: set[str]) -> dict:
    old = base / project_rel
    pdir = old.parent
    prel = posixpath.dirname(project_rel)
    new_dir = base / net10.OUT_DIR / prel
    files = []
    for dirpath, dirs, names in os.walk(pdir):
        dirs[:] = [d for d in dirs if d.lower() not in net10.SKIP_DIRS]
        files += [os.path.relpath(os.path.join(dirpath, n), pdir).replace("\\", "/") for n in names]
    info = net10.read_project(old.read_text(encoding="utf-8-sig"), files)
    pc = pdir / "packages.config"
    net10.merge_packages_config(info, pc.read_text(encoding="utf-8-sig") if pc.is_file() else None)
    compile_set = {c.lower() for c in info["compile"]}
    sources = {f: (pdir / f).read_text(encoding="utf-8-sig", errors="replace") for f in files if f.lower().endswith(".cs") and f.lower() in compile_set}
    config_file = next((pdir / n for n in ("Web.config", "web.config", "App.config", "app.config") if (pdir / n).is_file()), None)
    config_text = config_file.read_text(encoding="utf-8-sig", errors="replace") if config_file else None
    plan = plan_service(pdir, files, sources, config_text)
    notes = list(plan["notes"])
    if new_dir.exists():
        shutil.rmtree(new_dir)
    created: list[str] = []

    def put(rel: str, content: str | bytes):
        dest = new_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            dest.write_bytes(content)
        else:
            dest.write_text(content, encoding="utf-8", newline="\n")
        created.append(f"{net10.OUT_DIR}/{prel}/{rel}".replace("//", "/").lstrip("/"))

    dropped, rewritten = [], 0
    for f in sorted(sources):
        name = f.lower().rsplit("/", 1)[-1]
        text = sources[f]
        if name in ("assemblyinfo.cs", "global.asax.cs") or re.search(r"\bnew\s+(?:System\.ServiceModel\.)?(?:Web)?ServiceHost\s*\(", text):
            dropped.append(f)
            continue
        if f.lower().endswith(".asmx.cs"):
            from .service_api import rewrite_asmx
            text = rewrite_asmx(text)
            notes.append(f"{f}: ASMX service kept as a plain class (System.Web.Services removed); the REST and gRPC steps give it endpoints.")
        new, fnotes = rewrite_source(text)
        rewritten += new != text
        notes += [f"{f}: {n}" for n in fnotes]
        put(f, new)
    if dropped:
        notes.append("Not copied (hosting code, now Program.cs, or generated by the SDK): " + ", ".join(dropped) + ".")
    packages, pkg_notes = net10.map_packages(info["packages"], [r for r in info["refs"] if not r.lower().startswith("system.servicemodel")], sources)
    notes += pkg_notes
    packages = [p for p in packages if not p[0].lower().startswith("system.servicemodel")] + [(p, CORE_WCF_VERSION) for p in plan["packages"]]
    if config_text:
        data, cfg_notes, _ = net10.config_to_json(config_text)
        notes += [n for n in cfg_notes if "system.serviceModel" not in n]
        if plan["http_ports"]:
            data["Urls"] = ";".join(f"http://localhost:{p}" for p in plan["http_ports"])
        put("appsettings.json", json.dumps(data, indent=2) + "\n")
    namespaces = sorted({n for n in net10._namespaces(sources)} - {n for f in dropped for n in net10._namespaces({f: sources[f]})} | set())
    namespaces = [n for n in namespaces if any(n == c.rsplit(".", 1)[0] for c in list(plan["contracts"]) + [s["class"] for s in plan["services"]])] or namespaces[:8]
    name = info["props"].get("AssemblyName") or posixpath.splitext(posixpath.basename(project_rel))[0]
    put("Program.cs", program_cs(plan, namespaces, name))
    prefs = []
    for ref in info["project_refs"]:
        target = posixpath.normpath(posixpath.join(prel, ref.replace("\\", "/")))
        if target in converted:
            prefs.append(ref)
        else:
            depth = len([p for p in (net10.OUT_DIR + "/" + prel).split("/") if p])
            prefs.append(("../" * depth + target).replace("/", "\\"))
            notes.append(f"References {target}, which is not converted in this run: the .NET 10 project points at the old one.")
    props = {k: v for k, v in info["props"].items() if k in ("RootNamespace", "AssemblyName")}
    put(posixpath.basename(project_rel), net10._project_xml("Microsoft.NET.Sdk.Web", net10.TFM, props, packages, prefs, [], [], [], []))
    put(REPORT, report_md(name, plan, notes))
    endpoints = [{"service": s["class"], "address": ep.get("path") or ep["address"], "binding": ep["binding"], "contract": ep["contract"],
                  "supported": ep["supported"], "reason": ep.get("reason"), "port": ep.get("port")} for s in plan["services"] for ep in s["endpoints"]]
    return {"project": project_rel, "new_project": f"{net10.OUT_DIR}/{project_rel}", "files": created, "services": [s["class"] for s in plan["services"]],
            "endpoints": endpoints, "flags": plan["flags"], "notes": notes, "rewritten": rewritten, "metadata": plan["metadata"]}


def convert_services(base: Path, projects: list[dict], builder=None) -> tuple[list[str], list[str], dict]:
    """Runner step `corewcf`. Returns (changed, notes, {services: [...]})."""
    from .codebehind import build
    builder = builder or build
    wcf = [p for p in projects if p.get("kind") == "WCF service" and p["path"].lower().endswith("proj") and (base / p["path"]).is_file()]
    converted = {p["path"] for p in projects if p.get("kind") not in net10.UNSUPPORTED_KINDS or p in wcf}
    changed, notes, out = [], [], []
    for p in wcf:
        r = convert_project(base, p["path"], converted)
        ok, errors, _ = builder(base / r["new_project"])
        r["build_ok"] = ok
        r["errors"] = errors[:40]
        changed += r["files"]
        kept = sum(1 for e in r["endpoints"] if e["supported"])
        notes.append(f"{p['path']}: {len(r['services'])} service(s) on CoreWCF, {kept} of {len(r['endpoints'])} endpoint(s) kept, "
                     f"{len(r['flags'])} item(s) need a person; build {'passes' if ok else 'fails'}. See {posixpath.dirname(r['new_project'])}/{REPORT}.")
        out.append(r)
    return changed, notes, {"services": out}
