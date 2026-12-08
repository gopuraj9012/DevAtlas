"""Migration assistant phase 6.2: REST and gRPC front doors for WCF and ASMX services, generated from their contracts.

The SOAP endpoints of 6.1 stay for existing clients; new clients get, next to them in the same .NET 10 project:
- REST (step `rest_api`): a minimal API group per contract (`/api/<service>/<operation>`), GET for read-style operations
  with simple parameters and POST with a JSON body otherwise, faults as 400 problem details; for ASMX services marked
  [ScriptService], the old `/<Name>.asmx/<Method>` JSON calls keep working (`{"d": ...}`).
- gRPC (step `grpc_api`): `Protos/<service>.proto` (a message per operation, data contracts as messages, decimals as
  invariant strings, DateTime as Timestamp, lists as repeated fields), a service class calling the existing
  implementation, and the mapping between the old types and the generated ones.
Both write `SERVICE-CLIENTS.md` with each operation's old SOAP action, REST route and gRPC method, and how to move a client.
Operations with types the generator cannot map are left out and listed.
"""
from __future__ import annotations

import json
import posixpath
import re
from pathlib import Path

from . import net10

GRPC_VERSION = "2.85.0"
CLIENTS = "SERVICE-CLIENTS.md"
SIDECAR = ".devatlas-service-api.json"
SIMPLE = {"int": "int32", "int32": "int32", "long": "int64", "int64": "int64", "short": "int32", "byte": "int32", "uint": "uint32", "ulong": "uint64",
          "bool": "bool", "boolean": "bool", "string": "string", "double": "double", "float": "float", "single": "float",
          "decimal": "string", "datetime": "google.protobuf.Timestamp", "datetimeoffset": "google.protobuf.Timestamp", "guid": "string", "byte[]": "bytes", "char": "string"}
READ_VERBS = ("Get", "Find", "List", "Search", "Lookup", "Read", "Load", "Fetch", "Query", "Count", "Is", "Has", "Check", "Ping")
_COMMENT_OR_STRING = re.compile(r'@"(?:""|[^"])*"|"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)


def _strip(text: str) -> str:
    return _COMMENT_OR_STRING.sub(lambda m: m.group(0) if m.group(0).startswith(('"', '@"')) else "", text)


def _ns(text: str) -> str:
    m = re.search(r"^\s*namespace\s+([\w.]+)", text, re.M)
    return m.group(1) if m else ""


def snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()


def kebab(name: str) -> str:
    return snake(name).replace("_", "-")


def proto_prop(field: str) -> str:
    """The C# property protoc generates for a snake_case field."""
    return "".join(p[:1].upper() + p[1:] for p in field.split("_") if p)


def _split_params(s: str) -> list[tuple[str, str]]:
    out, depth, cur = [], 0, ""
    for ch in s + ",":
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        if ch == "," and depth == 0:
            p = re.sub(r"\[[^\]]*\]", "", cur).strip()
            p = re.sub(r"\s*=\s*.*$", "", p)
            if p:
                parts = p.rsplit(None, 1)
                if len(parts) == 2:
                    out.append((re.sub(r"^(?:ref|out|in|params)\s+", "", parts[0]).strip(), parts[1]))
            cur = ""
        else:
            cur += ch
    return out


# ------------------------------------------------------------------ reading the contracts

def read_services(sources: dict[str, str]) -> list[dict]:
    """WCF [ServiceContract] interfaces with their implementing class, and ASMX WebService classes."""
    contracts, classes, out = {}, {}, []
    for f, text in sources.items():
        clean = _strip(text)
        ns = _ns(clean)
        for m in re.finditer(r"((?:\[[^\]]*\]\s*)*)(?:public\s+|internal\s+)?(?:partial\s+)?interface\s+(\w+)[^{]*\{", clean):
            if not re.search(r"\bServiceContract\b", m.group(1)):
                continue
            body = _block(clean, m.end() - 1)
            sc_ns = re.search(r"ServiceContract\s*\([^)]*Namespace\s*=\s*\"([^\"]+)\"", m.group(1))
            ops = []
            for om in re.finditer(r"((?:\[[^\]]*\]\s*)+)([\w.<>\[\], ?]+?)\s+(\w+)\s*\(([^)]*)\)\s*;", body):
                if not re.search(r"\bOperationContract\b", om.group(1)):
                    continue
                ops.append({"name": om.group(3), "ret": om.group(2).strip(), "params": _split_params(om.group(4)),
                            "web": bool(re.search(r"\bWeb(Get|Invoke)\b", om.group(1))), "one_way": bool(re.search(r"IsOneWay\s*=\s*true", om.group(1)))})
            contracts[m.group(2)] = {"name": m.group(2), "full": f"{ns}.{m.group(2)}".strip("."), "ns": ns, "ops": ops, "file": f,
                                     "soap_ns": sc_ns.group(1) if sc_ns else "http://tempuri.org/"}
        for m in re.finditer(r"((?:\[[^\]]*\]\s*)*)(?:public\s+|internal\s+)?(?:sealed\s+|partial\s+)*class\s+(\w+)\s*(?::\s*([\w.,\s<>]+?))?\s*\{", clean):
            bases = [b.strip().rsplit(".", 1)[-1] for b in (m.group(3) or "").split(",") if b.strip()]
            classes[m.group(2)] = {"full": f"{ns}.{m.group(2)}".strip("."), "bases": bases, "file": f}
            if "WebService" in bases or re.search(r"\bWebService\s*\(", m.group(1)) or f.lower().endswith(".asmx.cs"):
                body = _block(clean, m.end() - 1)
                ops = [{"name": wm.group(3), "ret": wm.group(2).strip(), "params": _split_params(wm.group(4)), "web": False, "one_way": False}
                       for wm in re.finditer(r"((?:\[[^\]]*\]\s*)+)public\s+(?:virtual\s+)?([\w.<>\[\], ?]+?)\s+(\w+)\s*\(([^)]*)\)", body)
                       if re.search(r"\bWebMethod\b", wm.group(1))]
                if ops:
                    ws_ns = re.search(r"WebService\s*\([^)]*Namespace\s*=\s*\"([^\"]+)\"", m.group(1))
                    out.append({"kind": "asmx", "name": m.group(2), "full": f"{ns}.{m.group(2)}".strip("."), "impl": f"{ns}.{m.group(2)}".strip("."),
                                "ops": ops, "file": f, "script": bool(re.search(r"\bScriptService\b", m.group(1))),
                                "soap_ns": ws_ns.group(1) if ws_ns else "http://tempuri.org/"})
    for c in contracts.values():
        impl = next((v["full"] for v in classes.values() if c["name"] in v["bases"]), None)
        out.insert(0, {"kind": "wcf", "name": c["name"], "full": c["full"], "impl": impl, "ops": c["ops"], "file": c["file"], "script": False,
                       "soap_ns": c["soap_ns"]})
    return out


def _block(text: str, open_at: int) -> str:
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_at + 1:i]
    return text[open_at + 1:]


def read_data_types(sources: dict[str, str]) -> dict[str, dict]:
    """Classes and enums the operations can use: {short name: {full, enum: bool, fields: [(type, name)]}}."""
    out = {}
    for text in sources.values():
        clean = _strip(text)
        ns = _ns(clean)
        for m in re.finditer(r"((?:\[[^\]]*\]\s*)*)(?:public\s+)(?:sealed\s+|partial\s+)*(class|enum)\s+(\w+)[^{]*\{", clean):
            body = _block(clean, m.end() - 1)
            full = f"{ns}.{m.group(3)}".strip(".")
            if m.group(2) == "enum":
                out[m.group(3)] = {"full": full, "enum": True, "fields": []}
                continue
            dm = "DataContract" in m.group(1)
            fields = []
            for pm in re.finditer(r"((?:\[[^\]]*\]\s*)*)public\s+(?!static|const|override|class)([\w.<>\[\], ?]+?)\s+(\w+)\s*(\{\s*get;\s*set;\s*\}|;|=)", body):
                if dm and "DataMember" not in pm.group(1):
                    continue
                if pm.group(4) == "=":
                    continue
                fields.append((pm.group(2).strip(), pm.group(3)))
            out[m.group(3)] = {"full": full, "enum": False, "fields": fields, "data_contract": dm}
    return out


# ------------------------------------------------------------------ type mapping

def _norm(t: str) -> str:
    t = re.sub(r"\s+", "", t)
    return re.sub(r"^(?:global::)?System\.", "", t)


def element(t: str) -> tuple[str, str | None]:
    """-> (element type, collection kind 'array' | 'list' | None)."""
    t = _norm(t)
    if t.lower() == "byte[]":
        return t, None
    if t.endswith("[]"):
        return t[:-2], "array"
    m = re.fullmatch(r"(?:Collections\.Generic\.)?(List|IList|IEnumerable|ICollection|IReadOnlyList|IReadOnlyCollection|Collection)<(.+)>", t)
    if m:
        return m.group(2), "list"
    return t, None


def proto_type(t: str, types: dict) -> tuple[str | None, bool]:
    """-> (proto type or None when not mappable, repeated)."""
    el, coll = element(t)
    base = el.rstrip("?")
    if coll and element(base)[1]:
        return None, False   # nested collections
    low = base.lower()
    if low in SIMPLE:
        return SIMPLE[low], bool(coll)
    short = base.rsplit(".", 1)[-1]
    if short in types:
        return ("int32" if types[short]["enum"] else short), bool(coll)
    return None, False


def _unwrap_task(ret: str) -> tuple[str, bool]:
    r = _norm(ret)
    m = re.fullmatch(r"(?:Threading\.Tasks\.)?Task<(.+)>", r)
    if m:
        return m.group(1), True
    if re.fullmatch(r"(?:Threading\.Tasks\.)?Task", r):
        return "void", True
    return r, False


def to_proto(expr: str, t: str, types: dict) -> str:
    el, coll = element(t)
    if coll:
        inner = to_proto("x", el, types)
        return f"({expr} ?? Enumerable.Empty<{_cs_type(el, types)}>()).Select(x => {inner})"
    base = el.rstrip("?")
    low = base.lower()
    nullable = el.endswith("?")
    if low == "string":
        return f'({expr} ?? "")'
    if low == "char":
        return f"{expr}.ToString()"
    if low == "decimal":
        return f'({expr}?.ToString(CultureInfo.InvariantCulture) ?? "")' if nullable else f"{expr}.ToString(CultureInfo.InvariantCulture)"
    if low in ("datetime", "datetimeoffset"):
        conv = "Timestamp.FromDateTime(DateTime.SpecifyKind({0}.ToUniversalTime(), DateTimeKind.Utc))" if low == "datetime" else "Timestamp.FromDateTimeOffset({0})"
        return f"({expr} == null ? null : {conv.format(f'{expr}.Value')})" if nullable else conv.format(expr)
    if low == "guid":
        return f"{expr}.ToString()"
    if low == "byte[]":
        return f"ByteString.CopyFrom({expr} ?? Array.Empty<byte>())"
    short = base.rsplit(".", 1)[-1]
    if short in types and types[short]["enum"]:
        return f"(int){expr}"
    if short in types:
        return f"ProtoMap.ToProto({expr})"
    return f"{expr}{'.GetValueOrDefault()' if nullable else ''}"


def from_proto(expr: str, t: str, types: dict) -> str:
    el, coll = element(t)
    if coll:
        inner = from_proto("x", el, types)
        return f"{expr}.Select(x => {inner})" + (".ToArray()" if coll == "array" else ".ToList()")
    base = el.rstrip("?")
    low = base.lower()
    if low == "decimal":
        return f"decimal.Parse({expr}, CultureInfo.InvariantCulture)"
    if low == "datetime":
        return f"{expr}.ToDateTime()"
    if low == "datetimeoffset":
        return f"{expr}.ToDateTimeOffset()"
    if low == "guid":
        return f"Guid.Parse({expr})"
    if low == "char":
        return f"({expr}.Length > 0 ? {expr}[0] : default)"
    if low == "byte[]":
        return f"{expr}.ToByteArray()"
    if low in ("short", "byte"):
        return f"({base}){expr}"
    short = base.rsplit(".", 1)[-1]
    if short in types and types[short]["enum"]:
        return f"(global::{types[short]['full']}){expr}"
    if short in types:
        return f"ProtoMap.FromProto({expr})"
    return expr


def _cs_type(t: str, types: dict) -> str:
    base = t.rstrip("?")
    short = base.rsplit(".", 1)[-1]
    return f"global::{types[short]['full']}" + ("?" if t.endswith("?") and types[short]["enum"] else "") if short in types else t


def _used_types(svc: dict, types: dict) -> list[str]:
    seen: list[str] = []

    def visit(t):
        el, _ = element(t)
        short = el.rstrip("?").rsplit(".", 1)[-1]
        if short in types and short not in seen and not types[short]["enum"]:
            seen.append(short)
            for ft, _ in types[short]["fields"]:
                visit(ft)
    for op in svc["ops"]:
        visit(_unwrap_task(op["ret"])[0])
        for t, _ in op["params"]:
            visit(t)
    return seen


def mappable(op: dict, types: dict) -> str | None:
    """None when the operation can be mapped, else why not."""
    ret, _ = _unwrap_task(op["ret"])
    for t in [ret] + [p[0] for p in op["params"]]:
        if t == "void":
            continue
        pt, _ = proto_type(t, types)
        if pt is None:
            return f"type {t} cannot be mapped (dictionaries, object, DataSet and nested collections need a hand-written message)"
        short = element(t)[0].rstrip("?").rsplit(".", 1)[-1]
        if short in types and not types[short]["enum"]:
            for ft, fn in types[short]["fields"]:
                if proto_type(ft, types)[0] is None:
                    return f"{short}.{fn} ({ft}) cannot be mapped"
    return None


# ------------------------------------------------------------------ generation

def svc_short(svc: dict) -> str:
    return svc["name"][1:] if svc["kind"] == "wcf" and re.match(r"I[A-Z]", svc["name"]) else svc["name"]


def proto_file(services: list[dict], types: dict, csharp_ns: str, package: str) -> tuple[str, dict]:
    """One .proto for all services of a project (they share the data messages). -> (text, {service full name: [{op, request, reply}]})."""
    L = ['syntax = "proto3";', "", f'option csharp_namespace = "{csharp_ns}";', "", f"package {package};", ""]
    body, kept_by, svc_blocks = [], {}, []
    counts: dict[str, int] = {}
    for svc in services:
        for op in svc["ops"]:
            counts[op["name"]] = counts.get(op["name"], 0) + 1
    for svc in services:
        rpcs, kept = [], []
        for op in svc["ops"]:
            if op["web"] or mappable(op, types):
                continue
            prefix = svc_short(svc) if counts[op["name"]] > 1 else ""
            req, rep = f"{prefix}{op['name']}Request", f"{prefix}{op['name']}Reply"
            fields = []
            for i, (t, n) in enumerate(op["params"], 1):
                pt, rep_ = proto_type(t, types)
                fields.append(f"  {'repeated ' if rep_ else ''}{pt} {snake(n)} = {i};")
            body += [f"message {req} {{"] + fields + ["}", ""]
            ret, _ = _unwrap_task(op["ret"])
            if ret == "void":
                body += [f"message {rep} {{", "}", ""]
            else:
                pt, rep_ = proto_type(ret, types)
                body += [f"message {rep} {{", f"  {'repeated ' if rep_ else ''}{pt} result = 1;", "}", ""]
            rpcs.append(f"  rpc {op['name']} ({req}) returns ({rep});")
            kept.append({"op": op, "request": req, "reply": rep})
        if kept:
            svc_blocks += [f"// {svc['full']}", f"service {svc_short(svc)} {{"] + rpcs + ["}", ""]
            kept_by[svc["full"]] = kept
    used: list[str] = []
    for kept in kept_by.values():
        used += [t for t in _used_types({"ops": [k["op"] for k in kept]}, types) if t not in used]
    for short in used:
        body += [f"message {short} {{"]
        for i, (t, n) in enumerate(types[short]["fields"], 1):
            pt, rep_ = proto_type(t, types)
            body.append(f"  {'repeated ' if rep_ else ''}{pt} {snake(n)} = {i};")
        body += ["}", ""]
    text = "\n".join(body)
    if "google.protobuf.Timestamp" in text:
        L += ['import "google/protobuf/timestamp.proto";', ""]
    L += svc_blocks + body
    return "\n".join(L).rstrip() + "\n", kept_by


def grpc_service_cs(svc: dict, types: dict, kept: list[dict], ns: str) -> str:
    name = svc_short(svc)
    impl = f"global::{svc['impl']}"
    fault = "global::CoreWCF.FaultException" if svc["kind"] == "wcf" else None
    L = ["// Generated by DevAtlas Migration Assistant (phase 6.2): gRPC for " + svc["full"] + ", calling the existing implementation.",
         "using System;", "using System.Globalization;", "using System.Linq;", "using System.Threading.Tasks;", "using Google.Protobuf;",
         "using Google.Protobuf.WellKnownTypes;", "using Grpc.Core;", "", "#pragma warning disable CS1998 // synchronous implementations behind async overrides", "",
         f"namespace {ns}", "{",
         f"    public class {name}Rpc : {name}.{name}Base", "    {", f"        private readonly {impl} _impl;", "",
         f"        public {name}Rpc({impl} impl) {{ _impl = impl; }}", ""]
    for k in kept:
        op = k["op"]
        ret, is_task = _unwrap_task(op["ret"])
        args = ", ".join(from_proto(f"request.{proto_prop(snake(n))}", t, types) for t, n in op["params"])
        call = f"{'await ' if is_task else ''}_impl.{op['name']}({args})"
        L.append(f"        public override async Task<{k['reply']}> {op['name']}({k['request']} request, ServerCallContext context)")
        L.append("        {")
        L.append("            try")
        L.append("            {")
        if ret == "void":
            L += [f"                {call};", f"                return new {k['reply']}();"]
        else:
            L.append(f"                var result = {call};")
            pt, rep_ = proto_type(ret, types)
            if rep_:
                L.append(f"                var reply = new {k['reply']}();")
                L.append(f"                reply.Result.Add({to_proto('result', ret, types)});")
                L.append("                return reply;")
            else:
                L.append(f"                return new {k['reply']} {{ Result = {to_proto('result', ret, types)} }};")
        L.append("            }")
        if fault:
            L += [f"            catch ({fault} e)", "            {", "                throw new RpcException(new Status(StatusCode.InvalidArgument, e.Message));", "            }"]
        else:
            L += ["            catch (ArgumentException e)", "            {", "                throw new RpcException(new Status(StatusCode.InvalidArgument, e.Message));", "            }"]
        L += ["        }", ""]
    if L[-1] == "":
        L.pop()
    L += ["    }", "}"]
    return "\n".join(L) + "\n"


def proto_map_cs(svc_types: list[str], types: dict, ns: str) -> str:
    L = ["// Generated by DevAtlas Migration Assistant (phase 6.2): the old data contracts to and from the gRPC messages.",
         "using System;", "using System.Globalization;", "using System.Linq;", "using Google.Protobuf;", "using Google.Protobuf.WellKnownTypes;", "",
         f"namespace {ns}", "{", "    internal static partial class ProtoMap", "    {"]
    for short in svc_types:
        full = f"global::{types[short]['full']}"
        to, back, reps_to, reps_back = [], [], [], []
        for t, n in types[short]["fields"]:
            prop = proto_prop(snake(n))
            if element(t)[1]:
                reps_to.append(f"            m.{prop}.Add({to_proto('v.' + n, t, types)});")
                back.append(f"{n} = {from_proto('m.' + prop, t, types)}")
            else:
                to.append(f"{prop} = {to_proto('v.' + n, t, types)}")
                back.append(f"{n} = {from_proto('m.' + prop, t, types)}")
        L += [f"        public static {short} ToProto({full} v)", "        {", "            if (v == null) return null;",
              f"            var m = new {short} {{ {', '.join(to)} }};"] + reps_to + ["            return m;", "        }", "",
              f"        public static {full} FromProto({short} m) => m == null ? null : new {full} {{ {', '.join(back)} }};", ""]
    if L[-1] == "":
        L.pop()
    L += ["    }", "}"]
    return "\n".join(L) + "\n"


def rest_api_cs(svc: dict, types: dict, ns: str) -> tuple[str, list[dict]]:
    name = svc["name"][1:] if svc["kind"] == "wcf" and re.match(r"I[A-Z]", svc["name"]) else svc["name"]
    impl = f"global::{svc['impl']}"
    group = f"/api/{kebab(name)}"
    routes, records = [], []
    L = ["// Generated by DevAtlas Migration Assistant (phase 6.2): REST for " + svc["full"] + ", calling the existing implementation.",
         "using System;", "using System.Collections.Generic;", "using System.Threading.Tasks;", "using Microsoft.AspNetCore.Builder;", "using Microsoft.AspNetCore.Http;",
         "using Microsoft.AspNetCore.Routing;", "", f"namespace {ns}", "{", f"    public static class {name}Api", "    {",
         "        public static void Map(IEndpointRouteBuilder app)", "        {", f'            var api = app.MapGroup("{group}").WithTags("{name}");']
    fault = "global::CoreWCF.FaultException" if svc["kind"] == "wcf" else "ArgumentException"
    L.append(f"            api.AddEndpointFilter(async (ctx, next) => {{ try {{ return await next(ctx); }} catch ({fault} e) {{ return Results.Problem(e.Message, statusCode: 400); }} }});")
    for op in svc["ops"]:
        if op["web"]:
            continue
        ret, is_task = _unwrap_task(op["ret"])
        simple = all(element(t)[1] is None and t.rstrip("?").lower() in SIMPLE and t.lower() != "byte[]" for t, _ in op["params"])
        get = simple and op["name"].startswith(READ_VERBS)
        path = f"/{kebab(op['name'])}"
        call_args = ", ".join(n for _, n in op["params"]) if get else ", ".join(f"r.{n[:1].upper() + n[1:]}" for _, n in op["params"])
        call = f"{'await ' if is_task else ''}s.{op['name']}({call_args})"
        lam_params = (", ".join(f"{_cs_type(t, types)} {n}" for t, n in op["params"]) + ", " if get and op["params"] else "") if get else \
            (f"{op['name']}Request r, " if op["params"] else "")
        body = f"{{ {call}; return Results.NoContent(); }}" if ret == "void" else call
        L.append(f'            api.Map{"Get" if get else "Post"}("{path}", {"async " if is_task else ""}({lam_params}{impl} s) => {body});')
        if not get and op["params"]:
            records.append(f"        public record {op['name']}Request({', '.join(_cs_type(t, types) + ' ' + n[:1].upper() + n[1:] for t, n in op['params'])});")
        routes.append({"op": op["name"], "verb": "GET" if get else "POST", "route": group + path})
    if svc.get("script"):
        L.append(f"            // the old ASP.NET AJAX calls: POST /{svc['name']}.asmx/<Method> with a JSON body, answered as {{\"d\": result}}")
        for op in svc["ops"]:
            ret, is_task = _unwrap_task(op["ret"])
            args = ", ".join(f"r.{n[:1].upper() + n[1:]}" for _, n in op["params"])
            req = f"{op['name']}Request r, " if op["params"] else ""
            res = f"{{ {'await ' if is_task else ''}s.{op['name']}({args}); return Results.Json(new {{ d = (object)null }}); }}" if ret == "void" else \
                f"Results.Json(new {{ d = {'await ' if is_task else ''}s.{op['name']}({args}) }})"
            L.append(f'            app.MapPost("/{svc["name"]}.asmx/{op["name"]}", {"async " if is_task else ""}({req}{impl} s) => {res});')
            if op["params"] and not any(r.startswith(f"        public record {op['name']}Request(") for r in records):
                records.append(f"        public record {op['name']}Request({', '.join(_cs_type(t, types) + ' ' + n[:1].upper() + n[1:] for t, n in op['params'])});")
            routes.append({"op": op["name"], "verb": "POST", "route": f"/{svc['name']}.asmx/{op['name']}", "compat": True})
    L += ["        }"] + ([""] + records if records else []) + ["    }", "}"]
    return "\n".join(L) + "\n", routes


def rewrite_asmx(text: str) -> str:
    """An .asmx.cs class without System.Web.Services, so it compiles on .NET 10 and the generated APIs can call it."""
    out = re.sub(r"^\s*using\s+System\.Web\.Services(?:\.Protocols)?\s*;\s*\n", "", text, flags=re.M)
    out = re.sub(r"^\s*using\s+System\.Web\.Script\.Services\s*;\s*\n", "", out, flags=re.M)
    out = re.sub(r"\[\s*(?:System\.Web\.Services\.)?(?:WebService|WebServiceBinding|ScriptService|ToolboxItem|ScriptMethod)\b[^\]]*\]\s*\n?", "", out)
    out = re.sub(r"\[\s*(?:System\.Web\.Services\.)?WebMethod\b[^\]]*\]\s*", "// [WebMethod]\n        ", out)
    out = re.sub(r"(class\s+\w+\s*):\s*(?:System\.Web\.Services\.)?WebService\b\s*(,\s*)?", lambda m: m.group(1) + (": " if m.group(2) else ""), out)
    return out


def _clients_md(name: str, entries: list[dict], notes: list[str]) -> str:
    L = [f"# Moving {name} clients", "", "Generated by DevAtlas Migration Assistant (phase 6.2). The SOAP endpoints stay, so existing clients need no change. "
         "New clients can use REST (JSON) or gRPC instead.", ""]
    for e in entries:
        L += [f"## {e['service']}", "", "| Operation | Old SOAP action | REST | gRPC |", "|---|---|---|---|"]
        for op in e["ops"]:
            r = next((x for x in e.get("routes", []) if x["op"] == op["name"] and not x.get("compat")), None)
            g = next((k for k in e.get("grpc", []) if k["op"]["name"] == op["name"]), None)
            L.append(f"| {op['name']} | `{e['soap_ns'].rstrip('/')}/{e['service_name']}/{op['name']}` | {f'`{r['verb']} {r['route']}`' if r else '–'} | "
                     f"{f'`{e['grpc_service']}/{op['name']}`' if g else '–'} |")
        compat = [x for x in e.get("routes", []) if x.get("compat")]
        if compat:
            L += ["", "The old ASP.NET AJAX calls keep working: " + ", ".join(f"`POST {x['route']}`" for x in compat) + " (answered as `{\"d\": ...}`)."]
        L.append("")
    L += ["## Moving a client", "",
          "- **Stay on SOAP:** regenerate the proxy with `dotnet-svcutil` against `?wsdl` (System.ServiceModel.Http on .NET 10); nothing else changes.",
          "- **REST:** `HttpClient` with `PostAsJsonAsync`/`GetFromJsonAsync`; property names are camelCase JSON; faults come back as 400 problem details.",
          "- **gRPC:** add the `.proto` to the client with `GrpcServices=\"Client\"`, then `GrpcChannel.ForAddress(url)`. gRPC needs HTTP/2: use HTTPS, or a Kestrel endpoint with `Protocols = Http2`. "
          "Decimals travel as invariant-culture strings and DateTime as UTC Timestamps; faults come back as `StatusCode.InvalidArgument`.", ""]
    if notes:
        L += ["## Left out", ""] + [f"- {n}" for n in notes]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ the runner steps

def _target_dirs(base: Path, projects: list[dict]) -> list[tuple[dict, Path, Path]]:
    out = []
    for p in projects:
        if not p["path"].lower().endswith("proj"):
            continue
        old = (base / p["path"]).parent
        new = base / net10.OUT_DIR / posixpath.dirname(p["path"])
        out.append((p, old, new))
    return out


def _sources(old: Path) -> dict[str, str]:
    out = {}
    for f in sorted(old.rglob("*.cs")):
        rel = f.relative_to(old).as_posix()
        if any(part.lower() in net10.SKIP_DIRS for part in f.relative_to(old).parts):
            continue
        out[rel] = f.read_text(encoding="utf-8-sig", errors="replace")
    return out


def _add_to_project(csproj: Path, packages: list[tuple[str, str]], items: list[str]) -> None:
    text = csproj.read_text(encoding="utf-8")
    add = [f'    <PackageReference Include="{n}" Version="{v}" />' for n, v in packages if f'Include="{n}"' not in text]
    add += [i for i in items if i.strip() not in text]
    if add:
        text = text.replace("</Project>", "  <ItemGroup>\n" + "\n".join(add) + "\n  </ItemGroup>\n\n</Project>")
        csproj.write_text(text, encoding="utf-8", newline="\n")


def _add_to_program(program: Path, before_build: list[str], after_build: list[str]) -> bool:
    text = program.read_text(encoding="utf-8")
    anchor = "var app = builder.Build();"
    if anchor not in text:
        return False
    pre = "".join(x + "\n" for x in before_build if x not in text)
    post = "".join(x + "\n" for x in after_build if x not in text)
    text = text.replace(anchor, pre + anchor + ("\n" + post.rstrip("\n") if post else ""), 1)
    program.write_text(text, encoding="utf-8", newline="\n")
    return True


def add_apis(base: Path, projects: list[dict], kind: str, builder=None) -> tuple[list[str], list[str], dict]:
    """Runner steps `rest_api` (kind 'rest') and `grpc_api` (kind 'grpc'). Needs the project's src.net10 copy (corewcf or scaffold)."""
    from .codebehind import build
    builder = builder or build
    changed, notes, out = [], [], []
    for p, old, new in _target_dirs(base, projects):
        sources = _sources(old)
        services = [s for s in read_services(sources) if s["impl"]]
        if not services:
            continue
        csproj = new / posixpath.basename(p["path"])
        program = new / "Program.cs"
        if not csproj.is_file() or not program.is_file():
            notes.append(f"{p['path']}: no .NET 10 project yet; run the CoreWCF step (WCF) or the scaffold step (web apps with .asmx) first.")
            continue
        types = read_data_types(sources)
        package = snake(posixpath.splitext(posixpath.basename(p["path"]))[0].replace(".", "_")).replace("__", "_")
        root_ns = min((s["full"].rsplit(".", 1)[0] for s in services if "." in s["full"]), key=len, default="App")
        api_ns = f"{root_ns}.{'Api' if kind == 'rest' else 'Grpc'}"
        files, entries, left, before, after, used_all = [], [], [], [], [], []
        proto, kept_by = proto_file(services, types, api_ns, package) \
            if kind == "grpc" else ("", {})
        # .asmx code-behind is not copied by the scaffold (System.Web.Services); bring a compilable copy
        for s in services:
            if s["kind"] == "asmx" and not (new / s["file"]).is_file():
                dest = new / s["file"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(rewrite_asmx(sources[s["file"]]), encoding="utf-8", newline="\n")
                files.append(s["file"])
        for s in services:
            short = s["name"][1:] if s["kind"] == "wcf" and re.match(r"I[A-Z]", s["name"]) else s["name"]
            ops = [o for o in s["ops"] if not o["web"]]
            for o in s["ops"]:
                why = "already REST ([WebGet]/[WebInvoke])" if o["web"] else mappable(o, types) if kind == "grpc" else None
                if why:
                    left.append(f"{s['name']}.{o['name']}: {why}")
            if not ops:
                continue
            before.append(f"builder.Services.AddTransient<global::{s['impl']}>(); // {s['name']} for the {'REST' if kind == 'rest' else 'gRPC'} endpoints")
            entry = {"service": s["full"], "service_name": s["name"], "soap_ns": s["soap_ns"], "ops": ops, "grpc_service": f"{package}.{short}"}
            if kind == "rest":
                text, routes = rest_api_cs(s, types, api_ns)
                rel = f"Api/{short}Api.cs"
                (new / rel).parent.mkdir(parents=True, exist_ok=True)
                (new / rel).write_text(text, encoding="utf-8", newline="\n")
                files.append(rel)
                after.append(f"{api_ns}.{short}Api.Map(app); // REST for new clients (SERVICE-CLIENTS.md)")
                entry["routes"] = routes
            else:
                kept = kept_by.get(s["full"])
                if not kept:
                    continue
                (new / f"Grpc/{short}Rpc.cs").parent.mkdir(parents=True, exist_ok=True)
                (new / f"Grpc/{short}Rpc.cs").write_text(grpc_service_cs(s, types, kept, api_ns), encoding="utf-8", newline="\n")
                used_all += [t for t in _used_types({"ops": [k["op"] for k in kept]}, types) if t not in used_all]
                files.append(f"Grpc/{short}Rpc.cs")
                before.append("builder.Services.AddGrpc();")
                after.append(f"app.MapGrpcService<{api_ns}.{short}Rpc>(); // gRPC for new clients (HTTP/2; SERVICE-CLIENTS.md)")
                entry["grpc"] = kept
            entries.append(entry)
        if not entries:
            continue
        if kind == "grpc":
            prel = f"Protos/{package}.proto"
            (new / prel).parent.mkdir(parents=True, exist_ok=True)
            (new / prel).write_text(proto, encoding="utf-8", newline="\n")
            files.append(prel)
            _add_to_project(csproj, [("Grpc.AspNetCore", GRPC_VERSION)], [f'    <Protobuf Include="{prel.replace("/", chr(92))}" GrpcServices="Server" />'])
        if used_all:
            (new / "Grpc/ProtoMap.cs").write_text(proto_map_cs(used_all, types, api_ns), encoding="utf-8", newline="\n")
            files.append("Grpc/ProtoMap.cs")
        _add_to_program(program, list(dict.fromkeys(before)), list(dict.fromkeys(after)))
        files.append("Program.cs")
        # REST and gRPC can both run: SERVICE-CLIENTS.md covers what either step made (kept in a small JSON file beside it)
        side = new / SIDECAR
        prev = json.loads(side.read_text(encoding="utf-8")) if side.is_file() else {"entries": [], "left": {}}
        merged = []
        for e in entries:
            pe = next((x for x in prev["entries"] if x["service"] == e["service"]), {})
            merged.append({**pe, **e, "routes": e.get("routes") or pe.get("routes", []), "grpc": e.get("grpc") or pe.get("grpc", [])})
        merged += [x for x in prev["entries"] if x["service"] not in {e["service"] for e in entries}]
        prev["left"][kind] = left
        side.write_text(json.dumps({"entries": merged, "left": prev["left"]}, indent=1, default=list), encoding="utf-8", newline="\n")
        all_left = [f"{'REST' if k == 'rest' else 'gRPC'}: {x}" for k, v in sorted(prev["left"].items()) for x in v]
        (new / CLIENTS).write_text(_clients_md(posixpath.splitext(posixpath.basename(p["path"]))[0], merged, all_left), encoding="utf-8", newline="\n")
        files += [CLIENTS, SIDECAR]
        ok, errors, _ = builder(csproj)
        prefix = f"{net10.OUT_DIR}/{posixpath.dirname(p['path'])}/".replace("//", "/").lstrip("/")
        changed += [prefix + f for f in files]
        n_ops = sum(len(e.get("routes" if kind == "rest" else "grpc", [])) for e in entries)
        notes.append(f"{p['path']}: {'REST' if kind == 'rest' else 'gRPC'} for {len(entries)} service(s), {n_ops} operation(s); {len(left)} left out; "
                     f"build {'passes' if ok else 'fails'}. See {prefix}{CLIENTS}.")
        out.append({"project": p["path"], "services": [e["service"] for e in entries], "operations": n_ops, "left_out": left, "build_ok": ok,
                    "errors": errors[:40], "routes": [r for e in entries for r in e.get("routes", [])],
                    "rpcs": [f"{e['grpc_service']}/{k['op']['name']}" for e in entries for k in e.get("grpc", [])]})
    return changed, notes, {"projects": out}
