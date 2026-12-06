"""Entry-point inventory: every way into the system, and the auth that guards it.

Built from the code map (types, members, views) plus a light scan of the source text for things that live outside
classes: minimal API maps in Program.cs, Razor Pages auth conventions, Hangfire schedules, web.config <authorization>,
.svc files. Works with both the Roslyn model and the built-in parser.

Each entry answers "where does a request (or a job) come in, what handles it, and who is allowed to call it".
Auth is what the code says, from the most specific place that says something: the method, its class, a base class,
a global filter or fallback policy, a Razor Pages convention, or web.config. "open" means nothing was found, which
for an HTTP entry point is worth a look, not proof of a hole (auth can also live in middleware or a gateway).
"""
from __future__ import annotations

import posixpath
import re
from collections import Counter, defaultdict

MAX_ENTRIES = 5000
VERBS = ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS")

GROUPS = {
    "webforms_page": "web_ui", "razor_page": "web_ui", "blazor_page": "web_ui", "mvc_action": "web_ui",
    "webapi_action": "http_api", "minimal_api": "http_api", "asmx_operation": "http_api", "page_method": "http_api", "http_handler": "http_api",
    "health_check": "http_api",
    "wcf_operation": "service", "signalr_hub": "service", "grpc_service": "service",
    "background_service": "background", "hangfire_job": "background", "quartz_job": "background", "azure_function": "background",
    "windows_service": "background", "webjob": "background",
    "classic_asp_page": "web_ui",
    "program_main": "startup", "global_asax": "startup", "startup": "startup", "http_module": "startup", "middleware": "startup",
}
GROUP_LABEL = {"web_ui": "Web pages", "http_api": "HTTP APIs", "service": "Services (WCF, SignalR, gRPC)", "background": "Background and scheduled",
               "startup": "Startup and request pipeline"}
KIND_LABEL = {
    "webforms_page": "Web Forms page", "razor_page": "Razor Page", "blazor_page": "Blazor page", "mvc_action": "MVC action", "webapi_action": "Web API action",
    "minimal_api": "Minimal API", "asmx_operation": "ASMX web method", "page_method": "Page method (AJAX)", "http_handler": "HTTP handler (.ashx)",
    "health_check": "Health check", "classic_asp_page": "Classic ASP page", "wcf_operation": "WCF operation", "signalr_hub": "SignalR hub method", "grpc_service": "gRPC method",
    "background_service": "Hosted service", "hangfire_job": "Hangfire job", "quartz_job": "Quartz job", "azure_function": "Azure Function",
    "windows_service": "Windows service", "webjob": "WebJob", "program_main": "Program entry", "global_asax": "Global.asax",
    "startup": "Startup", "http_module": "HTTP module", "middleware": "Middleware",
}
# where an unauthenticated caller can reach it over the network
NETWORK_KINDS = {k for k, g in GROUPS.items() if g in ("web_ui", "http_api", "service")} | {"azure_function"}

ROLES_RX = re.compile(r"\bRoles?\s*=\s*\"([^\"]*)\"")
POLICY_RX = re.compile(r"\bPolicy\s*=\s*\"([^\"]*)\"")
# Roles = Constants.Roles.ADMINISTRATORS, Policy = Policies.CanEdit: a constant, shown by its name
ROLES_CONST_RX = re.compile(r"\bRoles?\s*=\s*([A-Za-z_][\w.]*)")
POLICY_CONST_RX = re.compile(r"\bPolicy\s*=\s*([A-Za-z_][\w.]*)")
SCHEMES_RX = re.compile(r"\bAuthenticationSchemes\s*=\s*\"([^\"]*)\"")
USERS_RX = re.compile(r"\bUsers\s*=\s*\"([^\"]*)\"")
FIRST_STRING_RX = re.compile(r"^\s*\(\s*\"([^\"]*)\"")

# text scans (source outside classes, or wiring that is easier to read as text)
MAP_RX = re.compile(r"\b(\w+)\s*\.\s*Map(Get|Post|Put|Delete|Patch|Methods|Fallback|HealthChecks|Hub|GrpcService)\s*(?:<\s*([\w.]+)\s*>)?\s*\(\s*(?:(?:@|\$)?\"([^\"]*)\")?")
GROUP_RX = re.compile(r"(?:var|RouteGroupBuilder|IEndpointRouteBuilder)\s+(\w+)\s*=\s*(\w+)\s*\.\s*MapGroup\s*\(\s*\"([^\"]*)\"\s*\)([^;]*);")
GROUP_AUTH_RX = re.compile(r"\b(\w+)\s*\.\s*(RequireAuthorization|AllowAnonymous)\s*\(([^;]*?)\)\s*;")
GLOBAL_FILTER_RX = re.compile(r"([\w.]*[Ff]ilters)\s*\.\s*Add\s*\(\s*new\s+(\w*Authoriz\w*)\s*\(([^;]*)", re.S)
CONVENTION_RX = re.compile(r"Conventions\s*\.\s*(AuthorizeFolder|AuthorizePage|AllowAnonymousToFolder|AllowAnonymousToPage|AuthorizeAreaFolder|AuthorizeAreaPage)\s*\(\s*\"([^\"]*)\"(?:\s*,\s*\"([^\"]*)\")?(?:\s*,\s*\"([^\"]*)\")?")
ENDPOINT_AUTH_RX = re.compile(r"\.\s*Map(Controllers|ControllerRoute|DefaultControllerRoute|RazorPages|BlazorHub|RazorComponents)\b[^;]*?\.\s*RequireAuthorization\s*\(([^;]*?)\)", re.S)
FALLBACK_RX = re.compile(r"FallbackPolicy\s*=\s*([^;]*RequireAuthenticatedUser[^;]*);", re.S)
HANGFIRE_RECURRING_RX = re.compile(r"RecurringJob\s*\.\s*AddOrUpdate\s*(?:<\s*([\w.]+)\s*>)?\s*\(\s*(?:\"([^\"]*)\"\s*,)?\s*([^;]*?)(?:,\s*(Cron\.\w+\([^)]*\)|\"[^\"]*\"))?\s*\)\s*;", re.S)
HANGFIRE_FIRE_RX = re.compile(r"BackgroundJob\s*\.\s*(Enqueue|Schedule)\s*(?:<\s*([\w.]+)\s*>)?\s*\(\s*([^;]{0,160})", re.S)
SVC_RX = re.compile(r"<%@\s*ServiceHost\b[^%]*?Service\s*=\s*\"([^\"]+)\"", re.S | re.I)
RAZOR_ATTR_RX = re.compile(r"^\s*@attribute\s+\[([^\]]+)\]", re.M)
WINDOWS_SERVICE_HOST_RX = re.compile(r"\.UseWindowsService\s*\(|HostFactory\s*\.\s*Run\s*\(")
TRIGGER_RX = re.compile(r"^(Http|Timer|Queue|ServiceBus|Blob|EventHub|EventGrid|CosmosDB|Kafka|RabbitMQ|Sql|SignalR|DurableClient|OrchestrationTrigger|ActivityTrigger)")

# web.config URL authorization
LOCATION_RX = re.compile(r"<location\b[^>]*\bpath\s*=\s*\"([^\"]*)\"[^>]*>(.*?)</location>", re.S | re.I)
AUTHZ_RX = re.compile(r"<authorization\b[^>]*>(.*?)</authorization>", re.S | re.I)
RULE_RX = re.compile(r"<(allow|deny)\b([^>]*)/?>", re.I)
AUTHN_MODE_RX = re.compile(r"<authentication\b[^>]*\bmode\s*=\s*\"(\w+)\"", re.I)


def _name(raw: str) -> str:
    s = (raw or "").strip().rstrip("?")
    s = re.sub(r"<.*>$", "", s)
    return s.rsplit(".", 1)[-1]


def _const(expr: str) -> str:
    """Constants.Roles.ADMINISTRATORS -> Roles.ADMINISTRATORS (the value isn't known without evaluating it)."""
    parts = expr.split(".")
    return ".".join(parts[-2:]) if len(parts) > 1 else expr


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _line(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def _statement(text: str, start: int, limit: int = 1500) -> str:
    """Text from start to the end of the statement (the next ';' outside brackets)."""
    depth, i, end = 0, start, min(len(text), start + limit)
    while i < end:
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                break
        elif c == ";" and depth <= 0:
            break
        i += 1
    return text[start:i]


# ---------------------------------------------------------------- auth

def _auth_from_attrs(attrs: list[dict], where: str, custom_auth: set[str]) -> dict | None:
    """The auth one list of attributes asks for, or None when it says nothing."""
    roles, policies, schemes, users, texts, custom = [], [], [], [], [], []
    anonymous = authorize = False
    for a in attrs or []:
        n, text = a["name"], a.get("text") or a["name"]
        if n == "AllowAnonymous":
            anonymous = True
            texts.append(text)
        elif n in ("Authorize", "AuthorizeView") or n in custom_auth:
            authorize = True
            texts.append(text)
            if n != "Authorize" and n != "AuthorizeView":
                custom.append(n)
            roles += [r.strip() for m in ROLES_RX.finditer(text) for r in m.group(1).split(",") if r.strip()]
            roles += [_const(m.group(1)) for m in ROLES_CONST_RX.finditer(text)]
            policies += [m.group(1) for m in POLICY_RX.finditer(text)]
            policies += [_const(m.group(1)) for m in POLICY_CONST_RX.finditer(text)]
            schemes += [m.group(1) for m in SCHEMES_RX.finditer(text)]
            users += [m.group(1) for m in USERS_RX.finditer(text)]
            pos = FIRST_STRING_RX.match(text[len(n):] if text.startswith(n) else text[text.find("("):] if "(" in text else "")
            if pos and not POLICY_RX.search(text) and not ROLES_RX.search(text) and not ROLES_CONST_RX.search(text):
                policies.append(pos.group(1))
        elif n == "PrincipalPermission":
            authorize = True
            texts.append(text)
            roles += [m.group(1) for m in re.finditer(r"\bRole\s*=\s*\"([^\"]*)\"", text)]
            users += [m.group(1) for m in re.finditer(r"\bName\s*=\s*\"([^\"]*)\"", text)]
    if anonymous and not authorize:
        return {"status": "anonymous", "roles": [], "policies": [], "source": where, "detail": "; ".join(texts)}
    if not authorize:
        return None
    status = "roles" if roles or users else "policy" if policies else "custom" if custom else "authenticated"
    return {"status": status, "roles": sorted(set(roles + users)), "policies": sorted(set(policies)), "schemes": sorted(set(schemes)),
            "source": where, "detail": "; ".join(texts), **({"anonymous_override": True} if anonymous else {})}


def _merge(inner: dict | None, outer: dict | None) -> dict | None:
    """Method-level and class-level [Authorize] both apply (all must pass); [AllowAnonymous] on the method wins."""
    if inner is None:
        return outer
    if outer is None or inner["status"] == "anonymous":
        return inner
    if outer["status"] == "anonymous":
        return inner
    status = inner["status"] if inner["status"] in ("roles", "policy", "custom") else outer["status"]
    return {"status": status, "roles": sorted(set(inner["roles"] + outer["roles"])), "policies": sorted(set(inner["policies"] + outer["policies"])),
            "schemes": sorted(set(inner.get("schemes", []) + outer.get("schemes", []))), "source": f"{inner['source']} + {outer['source']}",
            "detail": "; ".join(x for x in (inner["detail"], outer["detail"]) if x)}


def _webconfig_rules(body: str) -> dict | None:
    """First-match <allow>/<deny> rules -> a summary."""
    m = AUTHZ_RX.search(body)
    if not m:
        return None
    rules = []
    for rm in RULE_RX.finditer(m.group(1)):
        attrs = dict((k.lower(), v) for k, v in re.findall(r"(\w+)\s*=\s*\"([^\"]*)\"", rm.group(2)))
        rules.append((rm.group(1).lower(), attrs))
    if not rules:
        return None
    detail = " ".join(f"{a}({', '.join(f'{k}={v}' for k, v in at.items())})" for a, at in rules)
    roles = [r.strip() for a, at in rules if a == "allow" for r in at.get("roles", "").split(",") if r.strip()]
    users = [u.strip() for a, at in rules if a == "allow" for u in at.get("users", "").split(",") if u.strip() not in ("", "*", "?")]
    first = rules[0]
    if first[0] == "allow" and first[1].get("users", "").strip() in ("*", "?") and "roles" not in first[1]:
        return {"status": "anonymous", "roles": [], "policies": [], "source": "web.config", "detail": detail}
    denies_anon = any(a == "deny" and at.get("users", "").strip() in ("?", "*") for a, at in rules)
    if roles or users:
        return {"status": "roles", "roles": sorted(set(roles + users)), "policies": [], "source": "web.config", "detail": detail}
    if denies_anon:
        return {"status": "authenticated", "roles": [], "policies": [], "source": "web.config", "detail": detail}
    return {"status": "anonymous", "roles": [], "policies": [], "source": "web.config", "detail": detail}


# ---------------------------------------------------------------- inventory

def build_inventory(types: list[dict], views: list[dict], files: list[dict], roslyn: dict | None = None) -> dict:
    by_id = {t["id"]: t for t in types}
    by_name: dict[str, list[dict]] = defaultdict(list)
    for t in types:
        by_name[t["name"]].append(t)
    cs_files = [f for f in files if f["path"].lower().endswith(".cs")]
    texts = {f["path"]: _strip_comments(f["content"]) for f in cs_files}
    csproj_dirs = sorted({posixpath.dirname(f["path"]) for f in files if f["path"].lower().endswith((".csproj", ".vbproj"))}, key=len, reverse=True)

    def project_of(path: str, t: dict | None = None) -> str | None:
        if t is not None and t.get("project"):
            return t["project"]
        for d in csproj_dirs:
            if not d or path.startswith(d + "/"):
                return posixpath.basename(d) if d else None
        return None

    def ancestors(t: dict, seen: set | None = None) -> list[dict]:
        seen = seen or set()
        out = []
        for b in t.get("base_types", []):
            if b in by_id and b not in seen:
                seen.add(b)
                out.append(by_id[b])
                out += ancestors(by_id[b], seen)
        return out

    def base_names(t: dict) -> set[str]:
        names = {_name(b) for b in t.get("bases", [])} | set(t.get("all_bases") or [])
        for a in ancestors(t):
            names |= {_name(b) for b in a.get("bases", [])} | {a["name"]}
        return names

    # custom authorization attributes declared in this code (e.g. class AdminOnlyAttribute : AuthorizeAttribute)
    custom_auth = set()
    for t in types:
        if t["name"].endswith("Attribute") and base_names(t) & {"AuthorizeAttribute", "AuthorizationFilterAttribute", "IAuthorizationFilter", "IAsyncAuthorizationFilter",
                                                                  "AuthorizeAttributeBase", "IAuthorizeData"}:
            custom_auth.add(t["name"][: -len("Attribute")])
            custom_auth.add(t["name"])

    # ---- global rules
    globals_: dict[str, dict] = {}
    notes: list[str] = []
    for path, text in texts.items():
        for m in GLOBAL_FILTER_RX.finditer(text):
            recv, attr = m.group(1), m.group(2)
            if attr in ("AllowAnonymousFilter",):
                continue
            arg = m.group(3)[:200]
            a = {"status": "policy" if "Policy" in arg or "AuthorizationPolicyBuilder" in arg else "roles" if ROLES_RX.search(arg) else "authenticated",
                 "roles": [r.strip() for rm in ROLES_RX.finditer(arg) for r in rm.group(1).split(",") if r.strip()], "policies": [],
                 "source": f"global filter ({posixpath.basename(path)}:{_line(text, m.start())})", "detail": f"{recv}.Add(new {attr}(...))"}
            if "GlobalConfiguration" in recv or "HttpConfiguration" in recv or recv.startswith("config"):
                globals_.setdefault("webapi", a)
            elif "options" in recv.lower() or "Mvc" in recv or attr == "AuthorizeFilter":
                globals_.setdefault("core_mvc", a)
                globals_.setdefault("razor_page", a)
            else:
                globals_.setdefault("mvc", a)
        for m in ENDPOINT_AUTH_RX.finditer(text):
            target = "razor_page" if m.group(1) == "RazorPages" else "blazor_page" if m.group(1) in ("BlazorHub", "RazorComponents") else "core_mvc"
            arg = m.group(2).strip().strip('"')
            globals_.setdefault(target, {"status": "policy" if arg else "authenticated", "roles": [], "policies": [arg] if arg else [],
                                         "source": f"RequireAuthorization on Map{m.group(1)} ({posixpath.basename(path)}:{_line(text, m.start())})", "detail": m.group(0)[:200]})
        fm = FALLBACK_RX.search(text)
        if fm:
            globals_.setdefault("fallback", {"status": "authenticated", "roles": [], "policies": [], "source": f"fallback policy ({posixpath.basename(path)}:{_line(text, fm.start())})",
                                             "detail": fm.group(1).strip()[:200]})
    conventions: list[tuple[str, str, dict]] = []   # (kind: folder|page, path, auth)
    for path, text in texts.items():
        for m in CONVENTION_RX.finditer(text):
            fn, p1, p2, p3 = m.groups()
            is_area = "Area" in fn
            page_path = (f"/areas/{p1}{p2 or ''}" if is_area else p1).rstrip("/").lower() or "/"
            policy = (p3 if is_area else p2) or ""
            anon = fn.startswith("AllowAnonymous")
            auth = {"status": "anonymous" if anon else "policy" if policy else "authenticated", "roles": [], "policies": [policy] if policy and not anon else [],
                    "source": f"Razor Pages convention {fn} ({posixpath.basename(path)}:{_line(text, m.start())})", "detail": m.group(0)[:200]}
            conventions.append(("folder" if "Folder" in fn else "page", page_path, auth))

    # web.config URL authorization, by folder
    webconfig: list[tuple[str, dict]] = []   # (url-ish path prefix lower, auth); longest first
    auth_modes: set[str] = set()
    for f in files:
        if posixpath.basename(f["path"]).lower() != "web.config" or "/views/" in f["path"].lower():
            continue
        d = posixpath.dirname(f["path"]).lower()
        body = f["content"]
        for mm in AUTHN_MODE_RX.finditer(body):
            auth_modes.add(mm.group(1))
        without_locations = LOCATION_RX.sub("", body)
        base = _webconfig_rules(without_locations)
        if base:
            webconfig.append((d, base))
        for lm in LOCATION_RX.finditer(body):
            rules = _webconfig_rules(lm.group(2))
            if rules:
                loc = lm.group(1).strip("/").lower()
                webconfig.append((posixpath.join(d, loc) if d else loc, {**rules, "source": f"web.config <location path=\"{lm.group(1)}\">"}))
    webconfig.sort(key=lambda x: len(x[0]), reverse=True)
    if auth_modes:
        notes.append("web.config authentication mode: " + ", ".join(sorted(auth_modes)))

    def webconfig_auth(path: str) -> dict | None:
        p = path.lower()
        for prefix, a in webconfig:
            if not prefix or p == prefix or p.startswith(prefix + "/") or p.startswith(prefix + "."):
                return a
        return None

    def class_auth(t: dict) -> dict | None:
        a = _auth_from_attrs(t.get("attributes", []), f"[{t['name']}] class", custom_auth)
        if a is not None:
            return a
        for anc in ancestors(t):
            a = _auth_from_attrs(anc.get("attributes", []), f"base class {anc['name']}", custom_auth)
            if a is not None:
                return a
        return None

    def resolve_auth(t: dict | None, m: dict | None, scope: str, path: str | None = None) -> dict:
        a = _merge(_auth_from_attrs(m.get("attributes", []), "method", custom_auth) if m else None, class_auth(t) if t else None)
        if a is not None:
            return a
        g = globals_.get(scope) or globals_.get("fallback")
        if g is not None:
            return g
        if path:
            w = webconfig_auth(path)
            if w is not None:
                return w
        return {"status": "open", "roles": [], "policies": [], "source": "none found", "detail": ""}

    entries: list[dict] = []

    def add(kind: str, label: str, *, handler: str | None = None, type_id: str | None = None, view: str | None = None, file: str | None, line: int | None,
            verbs: list[str] | None = None, routes: list[str] | None = None, auth: dict | None = None, project: str | None = None, **extra) -> None:
        if len(entries) >= MAX_ENTRIES:
            return
        entries.append({
            "id": f"{kind}:{handler or type_id or view or label}:{(routes or [''])[0]}", "kind": kind, "group": GROUPS[kind], "label": label,
            "verbs": verbs or [], "routes": routes or [], "handler": handler, "type": type_id, "view": view, "file": file, "line": line,
            "project": project, "auth": auth, **{k: v for k, v in extra.items() if v not in (None, [], "")},
        })

    def first_member(t: dict, *names: str) -> dict | None:
        return next((m for n in names for m in t["members"] if m["name"] == n and m["kind"] in ("method", "constructor")), None)

    def has_attr(objs: list[dict | None], *names: str) -> bool:
        return any(a["name"] in names for o in objs if o for a in o.get("attributes", []))

    # ---- controllers (MVC, Web API, ASP.NET Core)
    for t in types:
        if t["layer"] != "Controller":
            continue
        bases = base_names(t)
        legacy_api = "ApiController" in bases and not {"Controller"} & bases
        core = bool(bases & {"ControllerBase"}) or any(a["name"] == "ApiController" for a in t.get("attributes", []))
        is_api = legacy_api or (core and "Controller" not in bases) or any(a["name"] == "ApiController" for a in t.get("attributes", []))
        if legacy_api:
            scope = "webapi"
        elif core or any(u.startswith("Microsoft.AspNetCore") for u in t.get("usings", [])) or "ControllerBase" in bases:
            scope = "core_mvc"
        else:
            scope = "mvc"
        for m in t["members"]:
            if not m.get("is_action"):
                continue
            http = m.get("http") or {}
            verbs = list(http.get("verbs") or [])
            if not verbs and legacy_api:
                verbs = [v for v in VERBS if m["name"].upper().startswith(v)][:1]
            csrf = has_attr([m, t], "ValidateAntiForgeryToken", "AutoValidateAntiforgeryToken") if (verbs and set(verbs) - {"GET", "HEAD", "OPTIONS"}) else None   # only explicit POST/PUT/DELETE/PATCH actions
            add("webapi_action" if is_api else "mvc_action", f"{t['name']}.{m['name']}", handler=m["id"], type_id=t["id"], file=t["file"], line=m.get("line"),
                verbs=verbs or ["ANY"], routes=http.get("routes") or [], auth=resolve_auth(t, m, scope), project=project_of(t["file"], t),
                csrf=csrf if not is_api else None)

    # ---- Razor Pages and Blazor routable components
    for v in views:
        if v["kind"] == "razor_page":
            rel = re.sub(r"^.*?(?:^|/)pages/", "", v["path"], flags=re.I)
            area = re.search(r"(?:^|/)areas/([^/]+)/pages/", v["path"], re.I)
            route = "/" + re.sub(r"(?:^|/)index$", "", re.sub(r"\.cshtml$", "", rel, flags=re.I), flags=re.I).strip("/")   # Admin/Index -> /Admin
            if area:
                route = f"/{area.group(1)}{route if route != '/' else ''}"
            if v.get("route"):
                route = v["route"] if v["route"].startswith("/") else (route.rstrip("/") + "/" + v["route"])
            pm = by_id.get(v.get("code_behind_type") or "")
            page_key = route.lower()
            conv = None
            for kind, p, a in sorted(conventions, key=lambda c: len(c[1]), reverse=True):
                if (kind == "page" and page_key == p) or (kind == "folder" and (page_key == p or page_key.startswith(p.rstrip("/") + "/") or p == "/")):
                    conv = a
                    break
            handlers = [m for m in (pm or {}).get("members", []) if m["kind"] == "method" and re.match(r"On(Get|Post|Put|Delete|Patch)", m["name"])]
            if not handlers:
                a = _merge(None, class_auth(pm) if pm else None) or conv or globals_.get("razor_page") or globals_.get("fallback") or \
                    {"status": "open", "roles": [], "policies": [], "source": "none found", "detail": ""}
                add("razor_page", v["name"], view=v["path"], type_id=pm["id"] if pm else None, file=v["path"], line=1, verbs=["GET"], routes=[route], auth=a,
                    project=project_of(v["path"], pm))
            for m in handlers:
                verb = re.match(r"On(Get|Post|Put|Delete|Patch)", m["name"]).group(1).upper()
                named = re.sub(r"^On(Get|Post|Put|Delete|Patch)(.*?)(Async)?$", r"\2", m["name"])
                r = route + (f"?handler={named}" if named else "")
                a = _merge(_auth_from_attrs(m.get("attributes", []), "method", custom_auth), class_auth(pm)) or conv or globals_.get("razor_page") \
                    or globals_.get("fallback") or {"status": "open", "roles": [], "policies": [], "source": "none found", "detail": ""}
                add("razor_page", f"{v['name']} {m['name']}", handler=m["id"], type_id=pm["id"], view=v["path"], file=pm["file"], line=m.get("line"), verbs=[verb],
                    routes=[r], auth=a, project=project_of(pm["file"], pm), csrf=None if verb == "GET" else True)
    for f in files:
        if not f["path"].lower().endswith(".razor"):
            continue
        content = f["content"].replace("\ufeff", "")
        routes = re.findall(r"^\s*@page\s+\"([^\"]*)\"", content, re.M)
        if not routes:
            continue
        attrs = [{"name": _name(a.split("(")[0].strip()), "text": a.strip(), "args": []} for a in RAZOR_ATTR_RX.findall(content)]
        a = _auth_from_attrs(attrs, "@attribute", custom_auth) or globals_.get("blazor_page") or globals_.get("fallback") or \
            {"status": "open", "roles": [], "policies": [], "source": "none found", "detail": ""}
        add("blazor_page", posixpath.basename(f["path"]), view=f["path"], file=f["path"], line=1, verbs=["GET"], routes=routes, auth=a, project=project_of(f["path"]))

    # ---- classic ASP: every .asp page is a way in; global.asa starts the application
    for v in views:
        a = v.get("asp")
        if not a:
            continue
        site = a.get("site") or ""
        url = "/" + (v["path"][len(site) + 1:] if site and v["path"].startswith(site + "/") else v["path"])
        if v["kind"] == "global_asa":
            add("global_asax", f"{v['name']} (classic ASP)", view=v["path"], file=v["path"], line=1, project=site or None)
            continue
        if v["kind"] != "classic_asp":
            continue
        if a.get("guarded_by"):
            g = a["guarded_by"][0]
            where = "this page" if g["in"] == v["path"] else posixpath.basename(g["in"])
            auth = {"status": "authenticated", "roles": [], "policies": [], "source": f"Session(\"{g['key']}\") check in {where}",
                    "detail": "If the Session value is empty the page redirects (login guard)"}
        elif a.get("windows_auth_any"):
            auth = {"status": "authenticated", "roles": [], "policies": [], "source": "Windows authentication (AUTH_USER/LOGON_USER)", "detail": "Relies on IIS authentication"}
        else:
            auth = {"status": "open", "roles": [], "policies": [], "source": "none found", "detail": "No Session guard or Windows authentication found in the page or its includes"}
        add("classic_asp_page", v["name"], view=v["path"], file=v["path"], line=1, verbs=["GET", "POST"] if a.get("posts") else ["GET"], routes=[url],
            auth=auth, project=site or None, notes=[f"{len(a.get('all_includes', []))} include{'s' if len(a.get('all_includes', [])) != 1 else ''}"] if a.get("all_includes") else None)

    # ---- Web Forms: pages, page methods, .asmx, .ashx
    app_roots = sorted({posixpath.dirname(f["path"]) for f in files if posixpath.basename(f["path"]).lower() == "web.config" and "/views/" not in f["path"].lower()}
                       | set(csproj_dirs), key=len, reverse=True)

    def url_of(path: str) -> str:
        for r in app_roots:
            if not r or path.startswith(r + "/"):
                return "/" + (path[len(r) + 1:] if r else path)
        return "/" + path

    for v in views:
        if v["kind"] not in ("webform", "web_service", "handler"):
            continue
        t = by_id.get(v.get("code_behind_type") or "")
        url = url_of(v["path"])
        if v["kind"] == "webform":
            load = first_member(t, "Page_Load", "OnLoad") if t else None
            events = len(v.get("events", []))
            add("webforms_page", v["name"], handler=load["id"] if load else None, type_id=t["id"] if t else None, view=v["path"], file=v["path"], line=1,
                verbs=["GET", "POST"], routes=[url], auth=resolve_auth(t, None, "webforms", v["path"]), project=project_of(v["path"], t),
                notes=[f"{events} server control event{'s' if events != 1 else ''} post back to it"] if events else None)
            for m in (t or {}).get("members", []):
                if m["kind"] == "method" and any(a["name"] == "WebMethod" for a in m.get("attributes", [])):
                    add("page_method", f"{v['name']} {m['name']}", handler=m["id"], type_id=t["id"], view=v["path"], file=t["file"], line=m.get("line"),
                        verbs=["POST"], routes=[f"{url}/{m['name']}"], auth=resolve_auth(t, m, "webforms", v["path"]), project=project_of(t["file"], t))
        elif v["kind"] == "web_service":
            target = t or next(iter(by_name.get((v.get("class") or v.get("inherits") or "").rsplit(".", 1)[-1], [])), None)
            ops = [m for m in (target or {}).get("members", []) if m["kind"] == "method" and any(a["name"] == "WebMethod" for a in m.get("attributes", []))]
            for m in ops:
                add("asmx_operation", f"{target['name']}.{m['name']}", handler=m["id"], type_id=target["id"], view=v["path"], file=target["file"], line=m.get("line"),
                    verbs=["POST"], routes=[f"{url}/{m['name']}"], auth=resolve_auth(target, m, "webforms", v["path"]), project=project_of(target["file"], target))
            if not ops:
                add("asmx_operation", v["name"], view=v["path"], file=v["path"], line=1, verbs=["POST"], routes=[url], auth=resolve_auth(None, None, "webforms", v["path"]),
                    project=project_of(v["path"]))
        else:
            pr = first_member(t, "ProcessRequest", "ProcessRequestAsync") if t else None
            add("http_handler", v["name"], handler=pr["id"] if pr else None, type_id=t["id"] if t else None, view=v["path"], file=v["path"], line=1,
                verbs=["ANY"], routes=[url], auth=resolve_auth(t, pr, "webforms", v["path"]), project=project_of(v["path"], t))

    # ---- WCF
    svc_routes: dict[str, str] = {}
    for f in files:
        if f["path"].lower().endswith(".svc"):
            m = SVC_RX.search(f["content"])
            if m:
                svc_routes[m.group(1).strip()] = url_of(f["path"])
    for t in types:
        if t["kind"] != "interface" or not any(a["name"] == "ServiceContract" for a in t.get("attributes", [])):
            continue
        impls = [by_id[i] for i in t.get("implemented_by", []) if i in by_id]
        for m in t["members"]:
            if m["kind"] != "method" or not any(a["name"] == "OperationContract" for a in m.get("attributes", [])):
                continue
            impl, impl_m = next(((it, im) for it in impls for im in it["members"] if im["kind"] == "method" and im["name"] == m["name"]), (None, None))
            route = next((svc_routes[i["full_name"]] for i in impls if i["full_name"] in svc_routes), None)
            web = next((a for a in m.get("attributes", []) if a["name"] in ("WebGet", "WebInvoke")), None)
            add("wcf_operation", f"{t['name']}.{m['name']}", handler=(impl_m or m)["id"], type_id=(impl or t)["id"], file=(impl or t)["file"],
                line=(impl_m or m).get("line"), verbs=(["GET"] if web and web["name"] == "WebGet" else ["POST"] if web else []),
                routes=[f"{route}/{m['name']}"] if route else [], auth=resolve_auth(impl, impl_m, "wcf", None) if impl else resolve_auth(t, m, "wcf", None),
                project=project_of((impl or t)["file"], impl or t), contract=t["id"],
                notes=None if impl else ["no implementation found in this code"])

    # ---- SignalR, gRPC, minimal APIs, health checks (from Map* calls), and their routes
    hub_routes: dict[str, str] = {}
    grpc_types: set[str] = set()
    for path, text in texts.items():
        groups: dict[str, tuple[str, dict | None]] = {}
        for gm in GROUP_RX.finditer(text):
            var, parent, prefix, chain = gm.groups()
            parent_prefix, parent_auth = groups.get(parent, ("", None))
            auth = None
            if "RequireAuthorization" in chain:
                arg = re.search(r"RequireAuthorization\s*\(([^)]*)\)", chain).group(1).strip().strip('"')
                auth = {"status": "policy" if arg else "authenticated", "roles": [], "policies": [arg] if arg else [], "source": f"group {prefix} RequireAuthorization", "detail": chain.strip()[:200]}
            elif "AllowAnonymous" in chain:
                auth = {"status": "anonymous", "roles": [], "policies": [], "source": f"group {prefix} AllowAnonymous", "detail": chain.strip()[:200]}
            groups[var] = (parent_prefix.rstrip("/") + "/" + prefix.strip("/"), auth or parent_auth)
        for am in GROUP_AUTH_RX.finditer(text):
            var, fn, arg = am.groups()
            if var in groups:
                arg = arg.strip().strip('"')
                groups[var] = (groups[var][0], {"status": "anonymous" if fn == "AllowAnonymous" else "policy" if arg else "authenticated", "roles": [],
                                                "policies": [arg] if arg and fn != "AllowAnonymous" else [], "source": f"group {groups[var][0]} {fn}", "detail": am.group(0)[:200]})
        for m in MAP_RX.finditer(text):
            recv, what, generic, route = m.groups()
            line = _line(text, m.start())
            stmt = _statement(text, m.start())          # the whole statement, including chained .RequireAuthorization()
            args = _statement(text, m.end())            # just the Map call arguments
            if what == "Hub":
                if generic:
                    hub_routes[_name(generic)] = route or ""
                continue
            if what == "GrpcService":
                if generic:
                    grpc_types.add(_name(generic))
                continue
            prefix, gauth = groups.get(recv, ("", None))
            full = (prefix.rstrip("/") + "/" + (route or "").lstrip("/")) if prefix else (route or "")
            full = full if full.startswith("/") else "/" + full
            a = None
            rq = re.search(r"\.\s*RequireAuthorization\s*\(", stmt)
            if rq:
                call = _statement(stmt, rq.end())[:300]
                names = re.findall(r"^\s*\"([^\"]*)\"|,\s*\"([^\"]*)\"", call)
                policies = [] if "=>" in call else [x or y for x, y in names]
                roles = [r.strip() for r in re.findall(r"RequireRole\s*\(\s*\"([^\"]*)\"", call)]
                a = {"status": "roles" if roles else "policy" if policies else "authenticated", "roles": roles, "policies": policies,
                     "source": "RequireAuthorization", "detail": ("RequireAuthorization(" + call + ")")[:200]}
            elif re.search(r"\.\s*AllowAnonymous\s*\(", stmt) or "[AllowAnonymous" in stmt:
                a = {"status": "anonymous", "roles": [], "policies": [], "source": "AllowAnonymous", "detail": ""}
            elif "[Authorize" in stmt:
                txt = re.search(r"\[(Authorize[^\]]*)\]", stmt).group(1)
                a = _auth_from_attrs([{"name": "Authorize", "text": txt, "args": []}], "lambda attribute", custom_auth)
            a = a or gauth or globals_.get("fallback") or {"status": "open", "roles": [], "policies": [], "source": "none found", "detail": ""}
            handler_name = re.match(r"\s*,\s*([\w.]+)\s*$", args)
            handler = None
            if handler_name:
                hn = handler_name.group(1).split(".")
                owner = by_name.get(hn[-2], []) if len(hn) >= 2 else []
                handler = next((mm["id"] for t in owner for mm in t["members"] if mm["name"] == hn[-1]), None)
            if what == "HealthChecks":
                add("health_check", f"Health check {full}", file=path, line=line, verbs=["GET"], routes=[full], auth=a, project=project_of(path))
                continue
            verbs = [what.upper()] if what in ("Get", "Post", "Put", "Delete", "Patch") else re.findall(r"\"(GET|POST|PUT|DELETE|PATCH)\"", stmt[:300]) or ["ANY"]
            add("minimal_api", f"{verbs[0]} {full}" if what != "Fallback" else "Fallback", handler=handler, file=path, line=line, verbs=verbs, routes=[full], auth=a,
                project=project_of(path))

    for t in types:
        bases = base_names(t)
        if t["kind"] == "class" and ("Hub" in bases or any(b.startswith("Hub<") for b in t.get("bases", []))) and "abstract" not in t.get("modifiers", []):
            route = hub_routes.get(t["name"])
            for m in t["members"]:
                if m["kind"] == "method" and "public" in m.get("modifiers", []) and m["name"] not in ("OnConnectedAsync", "OnDisconnectedAsync", "Dispose"):
                    add("signalr_hub", f"{t['name']}.{m['name']}", handler=m["id"], type_id=t["id"], file=t["file"], line=m.get("line"), routes=[route] if route else [],
                        auth=resolve_auth(t, m, "signalr"), project=project_of(t["file"], t))
        if t["name"] in grpc_types:
            for m in t["members"]:
                if m["kind"] == "method" and "override" in m.get("modifiers", []):
                    add("grpc_service", f"{t['name']}.{m['name']}", handler=m["id"], type_id=t["id"], file=t["file"], line=m.get("line"), verbs=["POST"],
                        auth=resolve_auth(t, m, "grpc"), project=project_of(t["file"], t))

    # ---- background work
    hosts_as_windows_service = any(WINDOWS_SERVICE_HOST_RX.search(tx) for tx in texts.values())
    for t in types:
        if t["kind"] != "class" or "abstract" in t.get("modifiers", []):
            continue
        bases = base_names(t)
        if bases & {"BackgroundService", "IHostedService"}:
            run = first_member(t, "ExecuteAsync", "StartAsync")
            add("background_service", t["name"], handler=run["id"] if run else None, type_id=t["id"], file=t["file"], line=(run or t).get("line"),
                project=project_of(t["file"], t), notes=["host runs as a Windows service (UseWindowsService / Topshelf)"] if hosts_as_windows_service else None)
        if "ServiceBase" in bases:
            start = first_member(t, "OnStart")
            add("windows_service", t["name"], handler=start["id"] if start else None, type_id=t["id"], file=t["file"], line=(start or t).get("line"),
                project=project_of(t["file"], t))
        if bases & {"IJob"}:
            run = first_member(t, "Execute")
            add("quartz_job", t["name"], handler=run["id"] if run else None, type_id=t["id"], file=t["file"], line=(run or t).get("line"), project=project_of(t["file"], t))
        if bases & {"IHttpModule"}:
            init = first_member(t, "Init")
            add("http_module", t["name"], handler=init["id"] if init else None, type_id=t["id"], file=t["file"], line=(init or t).get("line"), project=project_of(t["file"], t))
        # HttpApplication (Global.asax) implements IHttpHandler too, but it is the application, not a handler
        if bases & {"IHttpHandler", "IHttpAsyncHandler", "HttpTaskAsyncHandler"} and "HttpApplication" not in bases and not any(e["type"] == t["id"] for e in entries):
            pr = first_member(t, "ProcessRequest", "ProcessRequestAsync")
            add("http_handler", t["name"], handler=pr["id"] if pr else None, type_id=t["id"], file=t["file"], line=(pr or t).get("line"), verbs=["ANY"],
                auth=resolve_auth(t, pr, "webforms", t["file"]), project=project_of(t["file"], t), notes=["registered in web.config <handlers>, not an .ashx file"])
        if t["name"].endswith("Middleware") and (inv := first_member(t, "Invoke", "InvokeAsync")) and any(_name(p["type"]) == "HttpContext" for p in inv.get("params", [])):
            add("middleware", t["name"], handler=inv["id"], type_id=t["id"], file=t["file"], line=inv.get("line"), project=project_of(t["file"], t))
        for m in t["members"]:
            if m["kind"] != "method":
                continue
            fn_attr = next((a for a in m.get("attributes", []) if a["name"] in ("FunctionName", "Function")), None)
            trig = next(((p, a) for p in m.get("params", []) for a in p.get("attributes", []) if TRIGGER_RX.match(a["name"])), None)
            if not fn_attr and not trig:
                continue
            tname = trig[1]["name"].replace("Attribute", "") if trig else "?"
            ttext = trig[1].get("text", "") if trig else ""
            route = None
            verbs: list[str] = []
            auth = None
            if tname.startswith("HttpTrigger"):
                rm = re.search(r"Route\s*=\s*\"([^\"]*)\"", ttext)
                route = "/api/" + (rm.group(1) if rm else (fn_attr["args"][0] if fn_attr and fn_attr.get("args") else m["name"]))
                verbs = [v.upper() for v in re.findall(r"\"(get|post|put|delete|patch)\"", ttext, re.I)] or ["ANY"]
                lvl = re.search(r"AuthorizationLevel\.(\w+)", ttext)
                level = lvl.group(1) if lvl else "Function"
                auth = {"status": "anonymous" if level == "Anonymous" else "key", "roles": [], "policies": [], "source": "HttpTrigger AuthorizationLevel",
                        "detail": f"AuthorizationLevel.{level}" + (" (function key)" if level == "Function" else " (host/admin key)" if level in ("Admin", "System") else "")}
            schedule = re.search(r"\(\s*\"([^\"]+)\"", ttext).group(1) if tname.startswith("TimerTrigger") and re.search(r"\(\s*\"([^\"]+)\"", ttext) else None
            add("azure_function" if fn_attr else "webjob", (fn_attr["args"][0] if fn_attr and fn_attr.get("args") else f"{t['name']}.{m['name']}"), handler=m["id"],
                type_id=t["id"], file=t["file"], line=m.get("line"), verbs=verbs, routes=[route] if route else [], auth=auth, project=project_of(t["file"], t),
                trigger=tname.replace("Trigger", "") or None, schedule=schedule)
    for path, text in texts.items():
        for m in HANGFIRE_RECURRING_RX.finditer(text):
            generic, job_id, call, cron = m.groups()
            target = _name(generic) if generic else None
            add("hangfire_job", job_id or (f"{target} recurring" if target else "recurring job"), type_id=(by_name.get(target or "", [{}])[0] or {}).get("id"),
                file=path, line=_line(text, m.start()), project=project_of(path), trigger="Recurring", schedule=(cron or "").strip('"') or None,
                notes=[re.sub(r"\s+", " ", call.strip())[:120]])
        for m in HANGFIRE_FIRE_RX.finditer(text):
            fn, generic, call = m.groups()
            add("hangfire_job", f"{fn} {_name(generic) if generic else ''}".strip(), type_id=(by_name.get(_name(generic or ""), [{}])[0] or {}).get("id"),
                file=path, line=_line(text, m.start()), project=project_of(path), trigger="Fire-and-forget" if fn == "Enqueue" else "Delayed",
                notes=[re.sub(r"\s+", " ", call.strip())[:120]])

    # ---- startup: Main, top-level programs, Global.asax, Startup / OWIN
    seen_startup = set()
    for e in (roslyn or {}).get("entry_points", []):
        if e["kind"] == "top_level":
            add("program_main", e["label"], file=e["file"], line=e["line"], project=e.get("project"))
            seen_startup.add(e["file"])
    for t in types:
        bases = base_names(t)
        for m in t["members"]:
            if m["kind"] != "method":
                continue
            if m["name"] == "Main" and "static" in m.get("modifiers", []):
                add("program_main", f"{t['name']}.Main", handler=m["id"], type_id=t["id"], file=t["file"], line=m.get("line"), project=project_of(t["file"], t))
            elif "HttpApplication" in bases and m["name"] in ("Application_Start", "Application_BeginRequest", "Application_AuthenticateRequest",
                                                                "Application_AuthorizeRequest", "Application_PostAuthenticateRequest", "Application_Error"):
                add("global_asax", f"{t['name']}.{m['name']}", handler=m["id"], type_id=t["id"], file=t["file"], line=m.get("line"), project=project_of(t["file"], t))
            elif t["name"] == "Startup" and m["name"] in ("Configure", "ConfigureServices", "Configuration"):
                add("startup", f"{t['name']}.{m['name']}", handler=m["id"], type_id=t["id"], file=t["file"], line=m.get("line"), project=project_of(t["file"], t))
    if not (roslyn or {}).get("entry_points"):
        for path, text in texts.items():
            if posixpath.basename(path) == "Program.cs" and path not in seen_startup and not re.search(r"\bstatic\s+(?:async\s+)?\w+\s+Main\s*\(", text) \
                    and re.search(r"(WebApplication|Host)\.Create\w*Builder|builder\.Build\(\)", text):
                add("program_main", "Program.cs (top-level statements)", file=path, line=1, project=project_of(path))

    # ---- summary
    for e in entries:
        if e["auth"] is None and e["kind"] in NETWORK_KINDS:
            e["auth"] = {"status": "open", "roles": [], "policies": [], "source": "none found", "detail": ""}
    summary = {
        "total": len(entries),
        "groups": dict(Counter(e["group"] for e in entries)),
        "kinds": dict(Counter(e["kind"] for e in entries)),
        "auth": dict(Counter((e["auth"] or {}).get("status", "n/a") for e in entries if e["kind"] in NETWORK_KINDS)),
        "open_network": sum(1 for e in entries if e["kind"] in NETWORK_KINDS and (e["auth"] or {}).get("status") == "open"),
        "unprotected_posts": sum(1 for e in entries if e.get("csrf") is False),
        "globals": [{"scope": k, **v} for k, v in globals_.items()],
        "notes": notes,
        "truncated": len(entries) >= MAX_ENTRIES,
    }
    return {"entries": entries, "summary": summary}
