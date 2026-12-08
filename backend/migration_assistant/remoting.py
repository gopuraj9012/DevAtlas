"""Migration assistant phase 6.3: .NET Remoting and COM+ (Enterprise Services).

Neither runs on .NET 10 and neither has a mechanical port, so this step documents what has to be rebuilt and starts it:
- From the code map (built over the whole workspace, so callers in other projects count): each remoted type
  (MarshalByRefObject) and serviced component (ServicedComponent) in the chosen projects, its public contract, the
  interface clients use, how it is hosted (channel, port, URI, mode, from code or <system.runtime.remoting>), the COM+
  attributes with what replaces each on .NET 10, and every caller (file and line), plus client activation sites
  (Activator.GetObject, RegisterWellKnownClientType, <client> config).
- A gRPC service skeleton per server project in `src.net10/<Assembly>.Grpc/`: one .proto from the contract (the 6.2
  type mapping), a service class whose methods are TODO stubs naming the old method to port, and a Program.cs that
  listens with HTTP/2 on the old channel port.
The write-up is `src.net10/REMOTING-COMPLUS.md`.
"""
from __future__ import annotations

import os
import posixpath
import re
from pathlib import Path

from . import net10, service_api

REPORT = "REMOTING-COMPLUS.md"
REMOTE_BASES = {"MarshalByRefObject": "Remoting", "ServicedComponent": "COM+"}
# COM+ (System.EnterpriseServices) attributes and calls -> what to use on .NET 10
COMPLUS = {
    "Transaction": "Declarative (distributed) transactions: wrap the work in a `TransactionScope` or a database transaction. A transaction that spans two resources needs `TransactionManager.ImplicitDistributedTransactions = true` (Windows only) or a redesign (outbox, saga).",
    "AutoComplete": "Commit on success, abort on exception: complete the `TransactionScope` at the end of the method.",
    "ObjectPooling": "Object pooling: register the service as a singleton, or pool the expensive resource with `Microsoft.Extensions.ObjectPool`.",
    "JustInTimeActivation": "Just-in-time activation: a scoped or transient service in dependency injection.",
    "SecurityRole": "Role checks: `[Authorize(Roles = ...)]` or an authorization policy on the gRPC service.",
    "ComponentAccessControl": "Component access checks: ASP.NET Core authorization.",
    "ApplicationAccessControl": "Application access checks: ASP.NET Core authentication and authorization.",
    "ApplicationActivation": "Activation: `Server` ran out of process (now the gRPC host); `Library` ran in the caller's process (a plain class library is enough).",
    "ApplicationName": "The COM+ application name: no equivalent; name the gRPC host after it.",
    "ConstructionEnabled": "Construction strings: configuration through `IOptions<T>`.",
    "InterfaceQueuing": "Queued components: a message queue (Azure Service Bus, RabbitMQ) and a worker.",
    "EventClass": "Loosely coupled events: a message broker's publish and subscribe.",
    "Synchronization": "Synchronization: `lock` or `SemaphoreSlim` where state is shared.",
    "MustRunInClientContext": "Client context: no equivalent; pass what is needed as arguments.",
    "ContextUtil": "`ContextUtil.SetComplete/SetAbort/IsCallerInRole`: complete or dispose the `TransactionScope`, and `User.IsInRole` for roles.",
    "SharedProperty": "Shared property groups: `IMemoryCache` or a distributed cache.",
}
REG_SERVER = re.compile(r"RegisterWellKnownServiceType\s*\(\s*typeof\s*\(\s*([\w.]+)\s*\)\s*,\s*\"([^\"]*)\"\s*,\s*(?:System\.Runtime\.Remoting\.)?WellKnownObjectMode\.(\w+)")
REG_ACTIVATED = re.compile(r"RegisterActivatedServiceType\s*\(\s*typeof\s*\(\s*([\w.]+)\s*\)")
MARSHAL = re.compile(r"RemotingServices\.Marshal\s*\(\s*([^,]+?)\s*,\s*\"([^\"]*)\"")
CHANNEL = re.compile(r"new\s+(?:System\.Runtime\.Remoting\.Channels\.\w+\.)?(Tcp|Http|Ipc)(?:Server)?Channel\s*\(\s*([^)]*)\)")
CLIENT_GET = re.compile(r"Activator\.GetObject\s*\(\s*typeof\s*\(\s*([\w.]+)\s*\)\s*,\s*\"([^\"]*)\"")
CLIENT_REG = re.compile(r"RegisterWellKnownClientType\s*\(\s*typeof\s*\(\s*([\w.]+)\s*\)\s*,\s*\"([^\"]*)\"")


def _line(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def _comment_spans(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in service_api._COMMENT_OR_STRING.finditer(text) if m.group(0).startswith("/")]


def _in(spans: list[tuple[int, int]], i: int) -> bool:
    return any(a <= i < b for a, b in spans)


def _workspace_files(base: Path) -> list[dict]:
    files = []
    for root, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if d.lower() not in net10.SKIP_DIRS]
        for n in names:
            if n.lower().endswith((".cs", ".config")):
                p = Path(root) / n
                files.append({"path": p.relative_to(base).as_posix(), "content": p.read_text(encoding="utf-8-sig", errors="replace")})
    return files


def read_hosting(files: list[dict]) -> dict:
    """Remoting registrations, channels and client activation sites, from code and <system.runtime.remoting> config."""
    servers, channels, clients = [], [], []
    for f in files:
        text = f["content"]
        if f["path"].lower().endswith(".config"):
            if "system.runtime.remoting" not in text:
                continue
            svc = re.search(r"<service>(.*?)</service>", text, re.S)
            for m in re.finditer(r"<wellknown\b([^>]*)/?>", svc.group(1) if svc else ""):
                a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1)))
                servers.append({"type": a.get("type", "").split(",")[0].strip(), "uri": a.get("objectUri", ""), "mode": a.get("mode", ""),
                                "file": f["path"], "line": _line(text, (svc.start(1) if svc else 0) + m.start()), "from": "config"})
            for m in re.finditer(r"<activated\b([^>]*)/?>", svc.group(1) if svc else ""):
                a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1)))
                servers.append({"type": a.get("type", "").split(",")[0].strip(), "uri": "", "mode": "Client-activated", "file": f["path"],
                                "line": _line(text, (svc.start(1) if svc else 0) + m.start()), "from": "config"})
            for m in re.finditer(r"<channel\b([^>]*)/?>", text):
                a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1)))
                kind = (a.get("ref") or a.get("type", "")).split(",")[0].split(".")[-1].replace("Channel", "").replace("Server", "").lower()
                channels.append({"kind": kind or "?", "port": int(a["port"]) if a.get("port", "").isdigit() else None, "file": f["path"], "line": _line(text, m.start())})
            cl = re.search(r"<client\b[^>]*>(.*?)</client>", text, re.S)
            for m in re.finditer(r"<wellknown\b([^>]*)/?>", cl.group(1) if cl else ""):
                a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1)))
                clients.append({"type": a.get("type", "").split(",")[0].strip(), "url": a.get("url", ""), "file": f["path"],
                                "line": _line(text, cl.start(1) + m.start()), "how": "config"})
            continue
        spans = _comment_spans(text)
        for m in REG_SERVER.finditer(text):
            if _in(spans, m.start()):
                continue
            servers.append({"type": m.group(1), "uri": m.group(2), "mode": m.group(3), "file": f["path"], "line": _line(text, m.start()), "from": "code"})
        for m in REG_ACTIVATED.finditer(text):
            if _in(spans, m.start()):
                continue
            servers.append({"type": m.group(1), "uri": "", "mode": "Client-activated", "file": f["path"], "line": _line(text, m.start()), "from": "code"})
        for m in MARSHAL.finditer(text):
            if _in(spans, m.start()):
                continue
            servers.append({"type": "", "instance": m.group(1), "uri": m.group(2), "mode": "Marshal (one shared instance)", "file": f["path"],
                            "line": _line(text, m.start()), "from": "code"})
        for m in CHANNEL.finditer(text):
            if _in(spans, m.start()):
                continue
            port = re.match(r"\s*(\d+)\s*$", m.group(2))
            channels.append({"kind": m.group(1).lower(), "port": int(port.group(1)) if port else None, "file": f["path"], "line": _line(text, m.start())})
        for rx, how in ((CLIENT_GET, "Activator.GetObject"), (CLIENT_REG, "RegisterWellKnownClientType")):
            for m in rx.finditer(text):
                if _in(spans, m.start()):
                    continue
                clients.append({"type": m.group(1), "url": m.group(2), "file": f["path"], "line": _line(text, m.start()), "how": how})
    return {"servers": servers, "channels": channels, "clients": clients}


def _short(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def find_components(index: dict, hosting: dict, dirs: list[str]) -> list[dict]:
    """Remoted types and serviced components declared under `dirs` (project folders), with contract, hosting, COM+ features and callers."""
    types = {t["full_name"]: t for t in index["types"]}
    file_of = {}
    for t in index["types"]:
        for m in t["members"]:
            file_of[m["id"]] = t["file"]
    by_short: dict[str, list[dict]] = {}
    for t in index["types"]:
        by_short.setdefault(t["name"], []).append(t)
    out = []
    for t in index["types"]:
        tech = next((REMOTE_BASES[_short(b)] for b in t["bases"] if _short(b) in REMOTE_BASES), None)
        if not tech or t["kind"] != "class":
            continue
        if dirs and not any(t["file"].startswith(d + "/") or d == "" for d in dirs):
            continue
        ifaces = [b for b in t["bases"] if _short(b) not in REMOTE_BASES and any(x["kind"] == "interface" for x in by_short.get(_short(b), []))]
        iface_types = [x for b in ifaces for x in by_short.get(_short(b), []) if x["kind"] == "interface"]
        ops, callers = [], []
        for m in t["members"]:
            if m["kind"] != "method" or "public" not in m.get("modifiers", []) or "static" in m.get("modifiers", []) or "override" in m.get("modifiers", []):
                continue
            via = [im for it in iface_types for im in it["members"] if im["name"] == m["name"] and len(im.get("params", [])) == len(m.get("params", []))]
            seen, cb = set(), []
            for c in m.get("called_by", []) + [c for im in via for c in im.get("called_by", [])]:
                owner = c["id"].split("(")[0].rsplit(".", 1)[0]
                if owner == t["full_name"] or (c["id"], c["line"]) in seen:
                    continue
                seen.add((c["id"], c["line"]))
                cb.append({"caller": c["id"], "file": file_of.get(c["id"], ""), "line": c["line"], "confidence": c.get("confidence", "")})
            ops.append({"name": m["name"], "params": [(p["type"], p["name"]) for p in m.get("params", [])], "ret": m.get("return_type") or "void", "web": False,
                        "line": m.get("line"), "signature": m.get("signature", ""), "attributes": [a["name"] for a in m.get("attributes", [])],
                        "via": [im["id"] for im in via], "callers": cb})
            callers += cb
        host = [s for s in hosting["servers"] if s["type"] and (s["type"] == t["full_name"] or _short(s["type"]) == t["name"])]
        sites = [c for c in hosting["clients"] if _short(c["type"]) in {t["name"]} | {_short(i) for i in ifaces}]
        attrs = [a["name"] for a in t["attributes"]]
        complus = [(a, COMPLUS[a]) for a in dict.fromkeys(attrs + [a for o in ops for a in o["attributes"]]) if a in COMPLUS]
        out.append({"type": t["full_name"], "name": t["name"], "tech": tech, "file": t["file"], "line": t["line"], "interfaces": ifaces, "ops": ops,
                    "hosting": host, "client_sites": sites, "attributes": attrs, "complus": complus, "callers": callers})
    return out


def _assembly_attrs(files: list[dict], d: str) -> list[tuple[str, str]]:
    found = []
    for f in files:
        if f["path"].endswith(".cs") and (f["path"].startswith(d + "/") or d == ""):
            for m in re.finditer(r"\[\s*assembly\s*:\s*(\w+?)(?:Attribute)?\s*\(([^)]*)\)\s*\]", f["content"]):
                if m.group(1) in COMPLUS:
                    found.append((m.group(1), m.group(2).strip()))
    return found


def _uses_context_util(files: list[dict], d: str) -> bool:
    return any(f["path"].startswith(d + "/") and "ContextUtil." in f["content"] for f in files if f["path"].endswith(".cs"))


# ------------------------------------------------------------------ skeleton

def skeleton(name: str, comps: list[dict], types: dict, port: int | None) -> tuple[dict[str, str], dict]:
    """-> ({relative path: text}, {service full name: [{op, request, reply}]}) for a gRPC host named `name`."""
    package = service_api.snake(name.replace(".", "_")).replace("__", "_")
    ns = re.sub(r"[^\w.]", "_", name)
    svcs = [{"kind": "remoting", "name": c["name"], "full": c["type"], "ops": c["ops"], "impl": c["type"]} for c in comps]
    proto, kept_by = service_api.proto_file(svcs, types, ns, package)
    files = {f"Protos/{package}.proto": proto}
    reg = []
    for c in comps:
        kept = kept_by.get(c["type"])
        if not kept:
            continue
        L = [f"// Generated by DevAtlas Migration Assistant (phase 6.3): gRPC skeleton for {c['tech']} type {c['type']} ({c['file']}).",
             "// Each method is a stub: port the body of the old method named in its TODO, then delete the throw.",
             "using System.Threading.Tasks;", "using Grpc.Core;", "", f"namespace {ns}.Services", "{"]
        for a, why in c["complus"]:
            L.append(f"    // COM+ [{a}]: {why}")
        L += [f"    public class {c['name']}Rpc : global::{ns}.{c['name']}.{c['name']}Base", "    {"]
        for k in kept:
            op = k["op"]
            L += [f"        // TODO: port {c['type']}.{op['name']} ({c['file']}:{op['line']}): {op['signature']}",
                  f"        public override Task<global::{ns}.{k['reply']}> {op['name']}(global::{ns}.{k['request']} request, ServerCallContext context)",
                  "        {",
                  f"            throw new RpcException(new Status(StatusCode.Unimplemented, \"{c['name']}.{op['name']} is not ported yet\"));",
                  "        }", ""]
        L.pop()
        L += ["    }", "}"]
        files[f"Services/{c['name']}Rpc.cs"] = "\n".join(L) + "\n"
        reg.append(f"app.MapGrpcService<{ns}.Services.{c['name']}Rpc>();")
    files[f"{name}.csproj"] = "\n".join([
        '<Project Sdk="Microsoft.NET.Sdk.Web">', "  <PropertyGroup>", "    <TargetFramework>net10.0</TargetFramework>", "    <Nullable>disable</Nullable>",
        "    <ImplicitUsings>disable</ImplicitUsings>", f"    <RootNamespace>{ns}</RootNamespace>", "  </PropertyGroup>", "  <ItemGroup>",
        f'    <PackageReference Include="Grpc.AspNetCore" Version="{service_api.GRPC_VERSION}" />', "  </ItemGroup>", "  <ItemGroup>",
        f'    <Protobuf Include="Protos\\{package}.proto" GrpcServices="Server" />', "  </ItemGroup>", "</Project>", ""])
    files["Program.cs"] = "\n".join([
        f"// Generated by DevAtlas Migration Assistant (phase 6.3): gRPC host replacing the {'/'.join(sorted({c['tech'] for c in comps}))} server.",
        "using Microsoft.AspNetCore.Builder;", "using Microsoft.Extensions.DependencyInjection;", "",
        "var builder = WebApplication.CreateBuilder(args);", "builder.Services.AddGrpc();", "", "var app = builder.Build();", *reg,
        'app.MapGet("/", () => "gRPC only: use a gRPC client.");', "app.Run();", ""])
    files["appsettings.json"] = "\n".join([
        "{", '  "Kestrel": { "EndpointDefaults": { "Protocols": "Http2" } },',
        f'  "Urls": "http://localhost:{port or 5000}",', '  "Logging": { "LogLevel": { "Default": "Information", "Microsoft.AspNetCore": "Warning" } }', "}", ""])
    return files, kept_by


# ------------------------------------------------------------------ report

def report_md(projects: list[dict]) -> str:
    L = ["# .NET Remoting and COM+", "",
         "Generated by DevAtlas Migration Assistant (phase 6.3) from the code map. Neither technology runs on .NET 10: each type below needs a new "
         "home (a gRPC service is started for each server project) and each caller a new client. Review it before relying on it.", "",
         "| Type | Technology | Hosting | Methods | Callers | gRPC skeleton |", "|---|---|---|---|---|---|"]
    for p in projects:
        for c in p["components"]:
            host = "; ".join(f"{h['mode']} at `{h['uri']}`" if h["uri"] else h["mode"] for h in c["hosting"]) or ("COM+ application" if c["tech"] == "COM+" else "not registered in this code")
            L.append(f"| `{c['type']}` | {c['tech']} | {host} | {len(c['ops'])} | {len(c['callers'])} | {('`' + p['skeleton'] + '`') if p.get('skeleton') else '-'} |")
    for p in projects:
        L += ["", f"## {p['project']}", ""]
        if p["channels"]:
            L.append("Channels: " + ", ".join(f"{ch['kind']}{(' port ' + str(ch['port'])) if ch['port'] else ''} ({ch['file']}:{ch['line']})" for ch in p["channels"]) + ".")
        if p["assembly"]:
            L.append("Assembly attributes: " + ", ".join(f"`{a}({v})`" for a, v in p["assembly"]) + ".")
        if p.get("uses_context_util"):
            L.append(f"Uses {COMPLUS['ContextUtil']}")
        L += [f"- {n}" for n in p.get("notes", [])]
        for c in p["components"]:
            L += ["", f"### {c['type']} ({c['tech']})", "", f"Declared in `{c['file']}` line {c['line']}." +
                  (f" Clients use the interface {', '.join('`' + i + '`' for i in c['interfaces'])}, so a gRPC client wrapped in a class that implements it leaves callers unchanged." if c["interfaces"] else "")]
            for h in c["hosting"]:
                L.append(f"- Hosted: {h['mode']}{(' at `' + h['uri'] + '`') if h['uri'] else ''} ({h['from']}, {h['file']}:{h['line']}).")
            L += ["", "**Contract**", ""] + [f"- `{o['signature']}`" for o in c["ops"]]
            if c["complus"]:
                L += ["", "**COM+ features and their .NET 10 replacement**", ""] + [f"- `[{a}]`: {why}" for a, why in c["complus"]]
            L += ["", "**Callers**", ""]
            rows = [f"- `{o['name']}` from `{x['caller']}` ({x['file']}:{x['line']})" for o in c["ops"] for x in o["callers"]]
            L += rows or ["- None found in the code map (callers may be outside this codebase: scripts, other applications, COM clients)."]
            for s in c["client_sites"]:
                L.append(f"- Activation: `{s['how']}` of `{s['type']}` at `{s['url']}` ({s['file']}:{s['line']}). Replace with a `GrpcChannel` and the generated client.")
            left = [f"- `{o['name']}`: {why}" for o in c["ops"] if (why := o.get("left_out"))]
            if left:
                L += ["", "**Not in the gRPC skeleton**", ""] + left
    L += ["", "## Moving callers", "",
          "- **Remoting clients:** replace `Activator.GetObject(typeof(IX), url)` with `new X.XClient(GrpcChannel.ForAddress(url))`. Where callers use an "
          "interface, write one adapter class that implements it on top of the gRPC client, and hand that to the callers instead.",
          "- **COM+ clients:** `new Component()` becomes the gRPC client (out-of-process `Server` applications) or a plain class registered in DI "
          "(`Library` applications). Transactions no longer flow across the call: commit inside the service.",
          "- **Wire format:** decimals travel as invariant-culture strings and DateTime as UTC Timestamps; gRPC needs HTTP/2 (the skeleton sets it).",
          "- **State:** Singleton and client-activated objects kept state between calls; a gRPC service is created per call, so move that state into a "
          "singleton service or a store."]
    return "\n".join(L) + "\n"


def document_projects(base: Path, projects: list[dict], builder=None) -> tuple[list[str], list[str], dict]:
    """Runner step `remoting`."""
    from code_index import build_code_index
    from .codebehind import build
    builder = builder or build
    files = _workspace_files(base)
    cs_files = [f for f in files if f["path"].endswith(".cs")]
    chosen = [p for p in projects if p["path"].lower().endswith("proj")]
    dirs = [posixpath.dirname(p["path"]) for p in chosen]
    if not any(re.search(r"\b(MarshalByRefObject|ServicedComponent)\b", f["content"]) for f in cs_files
               if any(f["path"].startswith(d + "/") or d == "" for d in dirs)):
        return [], [], {"projects": []}
    index = build_code_index(cs_files)
    hosting = read_hosting(files)
    types = service_api.read_data_types({f["path"]: f["content"] for f in cs_files})
    changed, notes, out = [], [], []
    for p in chosen:
        d = posixpath.dirname(p["path"])
        comps = [c for c in find_components(index, hosting, [d]) if not any(c["file"].startswith(x + "/") and len(x) > len(d) for x in dirs)]
        if not comps:
            continue
        for c in comps:
            for o in c["ops"]:
                o["left_out"] = service_api.mappable(o, types)
        proj_text = (base / p["path"]).read_text(encoding="utf-8-sig", errors="replace") if (base / p["path"]).is_file() else ""
        asm = re.search(r"<AssemblyName>([^<]+)</AssemblyName>", proj_text)
        name = re.sub(r"[^\w.-]", "_", (asm.group(1) if asm else posixpath.splitext(posixpath.basename(p["path"]))[0]).strip(".")) + ".Grpc"   # a folder name, never a path
        chans = [ch for ch in hosting["channels"] if ch["file"].startswith(d + "/") or d == ""]
        ports = sorted(chans, key=lambda ch: ({"tcp": 0, "http": 1}.get(ch["kind"], 2), ch["file"], ch["line"]))
        port = next((ch["port"] for ch in ports if ch["port"]), None)
        entry = {"project": p["path"], "components": comps, "channels": chans, "assembly": _assembly_attrs(files, d),
                 "uses_context_util": _uses_context_util(files, d), "notes": [], "skeleton": None, "build_ok": None, "errors": []}
        if any(o["left_out"] is None for c in comps for o in c["ops"]):
            sk, _ = skeleton(name, comps, types, port)
            dest = base / net10.OUT_DIR / name
            for rel, text in sk.items():
                (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                (dest / rel).write_text(text, encoding="utf-8", newline="\n")
                changed.append(f"{net10.OUT_DIR}/{name}/{rel}")
            ok, errors, _ = builder(dest / f"{name}.csproj")
            entry.update(skeleton=f"{net10.OUT_DIR}/{name}", build_ok=ok, errors=errors[:40])
            if port:
                others = sorted({ch["port"] for ch in chans if ch["port"] and ch["port"] != port})
                entry["notes"].append(f"The gRPC host listens on port {port}, the old {next(ch['kind'] for ch in ports if ch['port'] == port)} channel's port, "
                                      f"HTTP/2 only (Urls in appsettings.json)" + (f"; the old channels on {', '.join(map(str, others))} have no counterpart." if others else "."))
        n_ops = sum(len(c["ops"]) for c in comps)
        notes.append(f"{p['path']}: {len(comps)} Remoting/COM+ type(s), {n_ops} method(s), {sum(len(c['callers']) for c in comps)} caller(s)"
                     + (f"; gRPC skeleton in {entry['skeleton']} (build {'passes' if entry['build_ok'] else 'fails'})" if entry["skeleton"] else "") + ".")
        out.append(entry)
    if out:
        (base / net10.OUT_DIR).mkdir(parents=True, exist_ok=True)
        (base / net10.OUT_DIR / REPORT).write_text(report_md(out), encoding="utf-8", newline="\n")
        changed.append(f"{net10.OUT_DIR}/{REPORT}")
        notes.append(f"See {net10.OUT_DIR}/{REPORT}.")
    summary = [{"project": e["project"], "skeleton": e["skeleton"], "build_ok": e["build_ok"], "errors": e["errors"],
                "components": [{"type": c["type"], "tech": c["tech"], "methods": len(c["ops"]), "callers": len(c["callers"]),
                                "hosting": [f"{h['mode']} {h['uri']}".strip() for h in c["hosting"]], "complus": [a for a, _ in c["complus"]],
                                "left_out": [f"{o['name']}: {o['left_out']}" for o in c["ops"] if o["left_out"]]} for c in comps]}
               for e in out for comps in [e["components"]]]
    return changed, notes, {"projects": summary}
