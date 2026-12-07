"""Migration assistant phase 5.1: the Web Forms markup model.

`parse_markup(text)` reads an .aspx, .ascx or .master file into a control tree: server controls (asp:*, user controls,
third-party prefixes, and HTML elements with runat="server"), their property elements and templates (Columns,
ItemTemplate, SelectParameters...), literal HTML, and the server code islands (<%# %> data binding, <%= %> / <%: %>
output, <%$ %> expressions, <% %> code). `page_model` flattens it into what the converter needs: controls with their
events, data-binding expressions and the fields they bind, data sources, validators, form fields, master page content
placeholders, user controls, and the control types the Razor Pages mapping (5.2) does not cover.

`read_site(project_dir)` reads every page, user control and master page of one Web Forms project and resolves the master
page chain, user controls (Register directives and web.config <pages><controls>) and third-party tag prefixes.
"""
from __future__ import annotations

import os
import posixpath
import re
import xml.etree.ElementTree as ET
from pathlib import Path

MARKUP_EXT = (".aspx", ".ascx", ".master")
SKIP_DIRS = {"bin", "obj", "packages", ".vs", ".git", "node_modules", "src.net10"}

# Web Forms control -> (category, Razor Pages target). Used to flag what 5.2 cannot map.
CONTROL_MAP: dict[str, tuple[str, str]] = {
    # inputs
    "TextBox": ("input", "<input asp-for> / <textarea asp-for>"),
    "DropDownList": ("input", "<select asp-for asp-items>"),
    "ListBox": ("input", "<select multiple asp-for asp-items>"),
    "CheckBox": ("input", "<input type=checkbox asp-for>"),
    "CheckBoxList": ("input", "checkbox per item"),
    "RadioButton": ("input", "<input type=radio>"),
    "RadioButtonList": ("input", "radio per item"),
    "HiddenField": ("input", "<input type=hidden asp-for>"),
    "FileUpload": ("input", "<input type=file> + IFormFile"),
    # buttons
    "Button": ("button", "<button type=submit asp-page-handler>"),
    "LinkButton": ("button", "<button type=submit asp-page-handler class=link>"),
    "ImageButton": ("button", "<button type=submit asp-page-handler><img></button>"),
    # display
    "Label": ("display", "<span> or <label for>"),
    "Literal": ("display", "@Model value"),
    "Localize": ("display", "IStringLocalizer"),
    "Image": ("display", "<img>"),
    "HyperLink": ("nav", "<a href>"),
    "LoginName": ("display", "@User.Identity.Name"),
    "LoginStatus": ("nav", "sign-in/sign-out link"),
    "LoginView": ("container", "@if (User.Identity.IsAuthenticated)"),
    "SiteMapPath": ("nav", "breadcrumb partial"),
    "Menu": ("nav", "nav partial"),
    "TreeView": ("nav", "nested <ul> partial"),
    # containers
    "Content": ("layout", "page body / @section"),
    "ContentPlaceHolder": ("layout", "@RenderBody() / @RenderSection()"),
    "Panel": ("container", "<div> / <fieldset>"),
    "PlaceHolder": ("container", "@if block"),
    "MultiView": ("container", "@switch on the active view"),
    "View": ("container", "case of @switch"),
    "UpdatePanel": ("container", "<div> (full post; add fetch() later if needed)"),
    "ScriptManager": ("layout", "dropped (scripts go in the layout)"),
    "ScriptManagerProxy": ("layout", "dropped"),
    "UpdateProgress": ("container", "<div> spinner"),
    "Timer": ("layout", "setInterval + fetch"),
    # data
    "GridView": ("data", "<table> + foreach + paging"),
    "DataGrid": ("data", "<table> + foreach + paging"),
    "Repeater": ("data", "@foreach"),
    "ListView": ("data", "@foreach with templates"),
    "DataList": ("data", "@foreach"),
    "DetailsView": ("data", "<dl> of fields"),
    "FormView": ("data", "form bound to a model"),
    "BulletedList": ("data", "<ul> + foreach"),
    "DataPager": ("data", "paging links"),
    "Chart": ("unsupported", "a JS chart or a .NET 10 charting library"),
    # grid fields
    "BoundField": ("field", "<td>@item.Field</td>"),
    "TemplateField": ("field", "<td>template</td>"),
    "HyperLinkField": ("field", "<td><a></td>"),
    "ButtonField": ("field", "<td><button></td>"),
    "CheckBoxField": ("field", "<td><input type=checkbox disabled></td>"),
    "CommandField": ("field", "<td>edit/delete buttons</td>"),
    "ImageField": ("field", "<td><img></td>"),
    "ListItem": ("item", "SelectListItem / <option>"),
    "Parameter": ("item", "query parameter"),
    "ControlParameter": ("item", "query parameter from a form field"),
    "QueryStringParameter": ("item", "query parameter from [FromQuery]"),
    "SessionParameter": ("item", "query parameter from session"),
    # data sources
    "SqlDataSource": ("datasource", "a repository method (Dapper) called from OnGet"),
    "ObjectDataSource": ("datasource", "the select method called from OnGet"),
    "EntityDataSource": ("datasource", "an EF Core query called from OnGet"),
    "LinqDataSource": ("datasource", "an EF Core query called from OnGet"),
    "XmlDataSource": ("datasource", "XDocument load in OnGet"),
    "SiteMapDataSource": ("datasource", "navigation model"),
    "AccessDataSource": ("unsupported", "move the data off Access first"),
    # validators
    "RequiredFieldValidator": ("validator", "[Required]"),
    "RegularExpressionValidator": ("validator", "[RegularExpression]"),
    "RangeValidator": ("validator", "[Range]"),
    "CompareValidator": ("validator", "[Compare] or a custom check"),
    "CustomValidator": ("validator", "IValidatableObject / ModelState.AddModelError"),
    "ValidationSummary": ("validator", "<div asp-validation-summary>"),
    # login controls
    "Login": ("unsupported", "ASP.NET Core Identity login page"),
    "CreateUserWizard": ("unsupported", "ASP.NET Core Identity register page"),
    "ChangePassword": ("unsupported", "ASP.NET Core Identity manage page"),
    "PasswordRecovery": ("unsupported", "ASP.NET Core Identity forgot-password page"),
    "Wizard": ("unsupported", "multi-step form, hand-written"),
    "ReportViewer": ("unsupported", "see phase 6.4 (reporting)"),
    "Calendar": ("input", "<input type=date>"),
    "AdRotator": ("unsupported", "hand-written"),
    "Xml": ("unsupported", "XSLT in code"),
    "Substitution": ("unsupported", "hand-written"),
}
HTML_TAGS = set("""a abbr address area article aside audio b base bdi bdo blockquote body br button canvas caption cite code col colgroup
data datalist dd del details dfn dialog div dl dt em embed fieldset figcaption figure footer form h1 h2 h3 h4 h5 h6 head header hr html
i iframe img input ins kbd label legend li link main map mark meta meter nav noscript object ol optgroup option output p param picture
pre progress q rp rt ruby s samp script section select small source span strong style sub summary sup table tbody td template textarea
tfoot th thead time title tr track u ul var video wbr center font frame frameset nobr tt big strike""".split())
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
CONTENT_CONTROLS = {"content", "contentplaceholder", "panel", "placeholder", "hyperlink", "linkbutton", "label", "literal", "view",
                    "updateprogress", "loginname", "button", "listitem", "localize"}
BIND_FIELD_RX = re.compile(r"\b(Eval|Bind|DataBinder\.Eval)\s*\(\s*(?:Container\.DataItem\s*,\s*)?\"([\w.]+)\"(?:\s*,\s*\"([^\"]*)\")?")
ITEM_FIELD_RX = re.compile(r"\bItem\.(\w+)")
CODE_RX = re.compile(r"<%(--.*?--%|@.*?|[#=:$]?.*?)%>", re.S)
ATTR_SCAN_RX = re.compile(r"\s*([\w:.\-]+)(?:\s*=\s*(\"(?:<%.*?%>|[^\"])*\"|'(?:<%.*?%>|[^'])*'|[^\s>\"']+))?", re.S)
EXPR_KIND = {"#": "bind", "=": "out", ":": "encoded", "$": "expression"}


def _line(text: str, i: int) -> int:
    return text.count("\n", 0, i) + 1


def _scan_tag(text: str, i: int) -> tuple[str, dict, bool, int] | None:
    """Parse an opening tag at text[i] == '<'. Returns (name, attrs, self_closing, end index) or None."""
    m = re.match(r"<([A-Za-z][\w]*(?::[\w.]+)?)", text[i:])
    if not m:
        return None
    name = m.group(1)
    j = i + m.end()
    attrs: dict[str, str] = {}
    while j < len(text):
        while j < len(text) and text[j] in " \t\r\n":
            j += 1
        if text.startswith("/>", j):
            return name, attrs, True, j + 2
        if j < len(text) and text[j] == ">":
            return name, attrs, False, j + 1
        if text.startswith("<%", j):   # a code island inside the tag, e.g. <option <%= sel %>>
            k = text.find("%>", j)
            if k < 0:
                return None
            attrs.setdefault("__code__", "")
            attrs["__code__"] += text[j:k + 2]
            j = k + 2
            continue
        am = ATTR_SCAN_RX.match(text, j)
        if not am or am.end() == j:
            j += 1
            continue
        val = am.group(2)
        if val and val[0] in "\"'":
            val = val[1:-1]
        attrs[am.group(1)] = val if val is not None else ""
        j = am.end()
    return None


def _lower_keys(a: dict) -> dict:
    return {k.lower(): v for k, v in a.items()}


def parse_markup(text: str) -> dict:
    """Read Web Forms markup into {directive, directive_attrs, registers[], tree[]} (nodes: control, prop, text, expr)."""
    text = text.lstrip("﻿")
    out = {"directive": None, "directive_attrs": {}, "registers": [], "tree": [], "imports": []}
    root: dict = {"t": "root", "children": []}
    stack: list[dict] = [root]
    i, n = 0, len(text)
    buf: list[str] = []
    buf_start = 0

    def flush():
        nonlocal buf
        if buf:
            s = "".join(buf)
            if s:
                stack[-1]["children"].append({"t": "text", "text": s, "line": _line(text, buf_start)})
            buf = []

    def add_text(s: str, at: int):
        nonlocal buf_start
        if not buf:
            buf_start = at
        buf.append(s)

    def add_tag_text(s: str, at: int):
        # a plain HTML tag can hold code islands in its attributes: keep them as expr nodes
        pos = 0
        for cm in CODE_RX.finditer(s):
            body = cm.group(1)
            if body.startswith("--"):
                continue
            add_text(s[pos:cm.start()], at + pos)
            flush()
            k = EXPR_KIND.get(body[:1], "code")
            stack[-1]["children"].append({"t": "expr", "kind": k, "code": (body[1:] if k != "code" else body).strip(), "line": _line(text, at + cm.start())})
            pos = cm.end()
        add_text(s[pos:], at + pos)

    while i < n:
        lt = text.find("<", i)
        if lt < 0:
            add_text(text[i:], i)
            break
        if lt > i:
            add_text(text[i:lt], i)
        i = lt
        if text.startswith("<%--", i):
            end = text.find("--%>", i)
            i = n if end < 0 else end + 4
            continue
        if text.startswith("<%", i):
            end = text.find("%>", i)
            end = n if end < 0 else end
            body = text[i + 2:end]
            if body.startswith("@"):
                m = re.match(r"@\s*(\w+)(.*)", body, re.S)
                if m:
                    kind, rest = m.group(1), m.group(2)
                    attrs = {}
                    for am in re.finditer(r"([\w:]+)\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)", rest):
                        attrs[am.group(1)] = am.group(2).strip("\"'")
                    if kind.lower() == "register":
                        out["registers"].append(_lower_keys(attrs))
                    elif kind.lower() == "import":
                        out["imports"].append(attrs.get("Namespace") or attrs.get("namespace"))
                    elif kind.lower() in ("page", "control", "master", "application"):
                        out["directive"] = kind.capitalize()
                        out["directive_attrs"] = _lower_keys(attrs)
            else:
                flush()
                k = EXPR_KIND.get(body[:1], "code")
                code = body[1:] if k != "code" else body
                stack[-1]["children"].append({"t": "expr", "kind": k, "code": code.strip(), "line": _line(text, i)})
            i = end + 2
            continue
        if text.startswith("<!--", i):
            end = text.find("-->", i)
            end = n if end < 0 else end + 3
            add_text(text[i:end], i)
            i = end
            continue
        if text.startswith("</", i):
            m = re.match(r"</\s*([\w]+(?::[\w.]+)?)\s*>", text[i:])
            if m:
                name = m.group(1)
                low = name.lower()
                # close the innermost matching server node (control or prop)
                closed = False
                for depth in range(len(stack) - 1, 0, -1):
                    node = stack[depth]
                    if node["t"] in ("control", "prop") and node["tag"].lower() == low:
                        if node["t"] == "control" and node.get("html") and node["nest"] > 0:
                            node["nest"] -= 1
                            break
                        flush()
                        del stack[depth:]
                        closed = True
                        break
                    if node["t"] == "control" and node.get("html") and node["tag"].lower() != low:
                        continue
                if not closed:
                    add_text(m.group(0), i)
                i += m.end()
                continue
        tag = _scan_tag(text, i)
        if not tag:
            add_text("<", i)
            i += 1
            continue
        name, attrs, self_close, end = tag
        low_attrs = _lower_keys(attrs)
        top = stack[-1]
        is_server_html = ":" not in name and low_attrs.get("runat", "").lower() == "server"
        if ":" in name or is_server_html:
            flush()
            prefix, _, cname = name.partition(":") if ":" in name else ("html", "", name)
            node = {"t": "control", "tag": name, "prefix": prefix, "name": cname if ":" in name else name.lower(), "attrs": attrs,
                    "id": low_attrs.get("id"), "line": _line(text, i), "children": [], "html": is_server_html, "nest": 0}
            top["children"].append(node)
            if not self_close and not (is_server_html and name.lower() in VOID_TAGS):
                stack.append(node)
            i = end
            continue
        # a property element or template directly inside a non-content server control
        if (top["t"] == "control" and not top.get("html") and top["name"].lower() not in CONTENT_CONTROLS
                and name.lower() not in HTML_TAGS):
            flush()
            node = {"t": "prop", "tag": name, "name": name, "attrs": attrs, "line": _line(text, i), "children": []}
            top["children"].append(node)
            if not self_close:
                stack.append(node)
            i = end
            continue
        # plain HTML: kept as text; count nesting of the same tag inside a server HTML element
        for fr in reversed(stack):
            if fr["t"] == "control" and fr.get("html"):
                if fr["tag"].lower() == name.lower() and not self_close and name.lower() not in VOID_TAGS:
                    fr["nest"] += 1
                break
        add_tag_text(text[i:end], i)
        i = end
    flush()
    out["tree"] = root["children"]
    return out


def _walk(nodes: list[dict], ctx: dict | None = None):
    """Yield (node, context) depth-first; context = {"container": id of the data control, "template": name}."""
    ctx = ctx or {}
    for nd in nodes:
        yield nd, ctx
        if nd["t"] == "control":
            sub = ctx
            if CONTROL_MAP.get(nd["name"], ("",))[0] == "data":
                sub = {**ctx, "container": nd.get("id") or nd["name"]}
            yield from _walk(nd["children"], sub)
        elif nd["t"] == "prop":
            yield from _walk(nd["children"], {**ctx, "template": nd["name"]} if nd["name"].endswith("Template") else ctx)


def _bound_fields(code: str) -> list[dict]:
    out = []
    for m in BIND_FIELD_RX.finditer(code):
        out.append({"fn": "Bind" if m.group(1) == "Bind" else "Eval", "field": m.group(2), "format": m.group(3)})
    for m in ITEM_FIELD_RX.finditer(code):   # strongly typed binding (ItemType + Item.X)
        out.append({"fn": "Item", "field": m.group(1), "format": None})
    return out


def page_model(path: str, text: str, prefixes: dict[str, dict] | None = None) -> dict:
    """The flattened model of one .aspx/.ascx/.master. `prefixes` maps a tag prefix to its registration (web.config or site)."""
    parsed = parse_markup(text)
    d = parsed["directive_attrs"]
    low = path.lower()
    kind = "master" if low.endswith(".master") else "control" if low.endswith(".ascx") else "page"
    regs = {r.get("tagprefix", "").lower(): r for r in parsed["registers"] if r.get("tagprefix")}
    all_prefixes = {**{k.lower(): v for k, v in (prefixes or {}).items()}, **regs}
    m = {"path": path, "kind": kind, "title": d.get("title"), "master": d.get("masterpagefile"), "code_behind": d.get("codebehind") or d.get("codefile"),
         "inherits": d.get("inherits"), "item_types": [], "view_state": (d.get("enableviewstate") or "").lower() != "false",
         "auto_event_wireup": (d.get("autoeventwireup") or "true").lower() == "true",
         "controls": [], "events": [], "bindings": [], "data_sources": [], "validators": [], "fields": [], "placeholders": [], "contents": [],
         "user_controls": [], "unmapped": [], "third_party": [], "code_blocks": 0, "imports": parsed["imports"], "tree": parsed["tree"]}
    unmapped: dict[str, int] = {}
    for nd, ctx in _walk(parsed["tree"]):
        if nd["t"] == "expr":
            if nd["kind"] == "code":
                m["code_blocks"] += 1
            elif nd["kind"] in ("bind", "out", "encoded"):
                m["bindings"].append({"kind": nd["kind"], "code": nd["code"], "fields": _bound_fields(nd["code"]), "line": nd["line"],
                                      "container": ctx.get("container"), "template": ctx.get("template")})
            continue
        if nd["t"] != "control":
            continue
        a = _lower_keys(nd["attrs"])
        prefix = nd["prefix"].lower()
        ctype = nd["name"]
        entry = {"id": nd.get("id"), "type": nd["tag"], "name": ctype, "line": nd["line"], "container": ctx.get("container"), "template": ctx.get("template")}
        if prefix == "html":
            entry["category"] = "html"
        elif prefix == "asp":
            cat = CONTROL_MAP.get(ctype, ("unknown", ""))[0]
            entry["category"] = cat
            if cat in ("unknown", "unsupported"):
                unmapped[ctype] = unmapped.get(ctype, 0) + 1
        else:
            reg = all_prefixes.get(prefix, {})
            if reg.get("src"):
                entry["category"] = "user_control"
                m["user_controls"].append({"id": nd.get("id"), "tag": nd["tag"], "src": reg["src"], "line": nd["line"]})
            else:
                entry["category"] = "third_party"
                m["third_party"].append({"id": nd.get("id"), "tag": nd["tag"], "namespace": reg.get("namespace"), "assembly": reg.get("assembly"), "line": nd["line"]})
                unmapped[nd["tag"]] = unmapped.get(nd["tag"], 0) + 1
        if a.get("itemtype"):
            m["item_types"].append(a["itemtype"])
        m["controls"].append(entry)
        for k, v in nd["attrs"].items():
            if "<%" in (v or ""):
                for cm in CODE_RX.finditer(v):
                    body = cm.group(1)
                    kind = EXPR_KIND.get(body[:1], "code")
                    if kind in ("bind", "out", "encoded"):
                        m["bindings"].append({"kind": kind, "code": body[1:].strip(), "fields": _bound_fields(body), "line": nd["line"],
                                              "container": ctx.get("container"), "template": ctx.get("template"), "control": nd.get("id"), "attribute": k})
            kl = k.lower()
            if kl.startswith("on") and kl not in ("onclientclick",) and re.fullmatch(r"\w+", v or "") and prefix != "html":
                m["events"].append({"control": nd.get("id"), "type": nd["tag"], "event": k[2:], "handler": v, "line": nd["line"]})
            if prefix == "html" and kl == "onserverclick":
                m["events"].append({"control": nd.get("id"), "type": nd["tag"], "event": "ServerClick", "handler": v, "line": nd["line"]})
        cat = entry["category"]
        if ctype == "ContentPlaceHolder":
            m["placeholders"].append(nd.get("id"))
        elif ctype == "Content":
            m["contents"].append({"placeholder": a.get("contentplaceholderid"), "line": nd["line"]})
        elif cat == "datasource":
            ds = {"id": nd.get("id"), "type": ctype, "line": nd["line"]}
            for key in ("selectcommand", "insertcommand", "updatecommand", "deletecommand", "connectionstring", "selectmethod", "typename",
                        "dataobjecttypename", "insertmethod", "updatemethod", "deletemethod", "entitysetname", "tablename"):
                if a.get(key):
                    ds[key] = a[key]
            ds["parameters"] = [{"set": p["name"], "kind": c["name"], **{("value_type" if k == "type" else k): v for k, v in _lower_keys(c["attrs"]).items()}}
                                for p in nd["children"] if p["t"] == "prop"
                                for c in p["children"] if c["t"] == "control"]
            m["data_sources"].append(ds)
        elif cat == "validator" and ctype != "ValidationSummary":
            m["validators"].append({"id": nd.get("id"), "type": ctype, "control": a.get("controltovalidate"), "message": a.get("errormessage") or a.get("text"),
                                    **{("value_type" if k == "type" else k): a[k] for k in ("validationexpression", "minimumvalue", "maximumvalue", "type", "controltocompare", "operator",
                                                         "valuetocompare", "clientvalidationfunction", "onservervalidate") if a.get(k)},
                                    "line": nd["line"]})
        elif cat == "input" and not ctx.get("container"):
            f = {"id": nd.get("id"), "type": ctype, "line": nd["line"]}
            for key in ("textmode", "maxlength", "rows", "value", "text", "autopostback", "datatextfield", "datavaluefield", "datasourceid", "readonly"):
                if a.get(key):
                    f[key] = a[key]
            f["items"] = [{"value": _lower_keys(c["attrs"]).get("value"), "text": _lower_keys(c["attrs"]).get("text") or "".join(
                t["text"] for t in c["children"] if t["t"] == "text").strip()} for c in nd["children"] if c["t"] == "control" and c["name"] == "ListItem"]
            m["fields"].append(f)
    m["unmapped"] = [{"type": k, "count": v} for k, v in sorted(unmapped.items())]
    return m


def summary(model: dict) -> dict:
    """The small part of a page model that the code index keeps."""
    cats: dict[str, int] = {}
    for c in model["controls"]:
        cats[c["category"]] = cats.get(c["category"], 0) + 1
    return {"controls": len(model["controls"]), "categories": cats, "bindings": len(model["bindings"]), "events": len(model["events"]),
            "data_sources": [d["type"] for d in model["data_sources"]], "validators": len(model["validators"]), "fields": len(model["fields"]),
            "placeholders": model["placeholders"], "contents": [c["placeholder"] for c in model["contents"]], "code_blocks": model["code_blocks"],
            "unmapped": [u["type"] for u in model["unmapped"]]}


def resolve(page_rel: str, src: str | None) -> str | None:
    """'~/x' is relative to the project root; anything else to the page's folder. Returns a project-relative path."""
    if not src:
        return None
    s = src.replace("\\", "/")
    if s.startswith("~/"):
        return posixpath.normpath(s[2:])
    if s.startswith("/"):
        return posixpath.normpath(s.lstrip("/"))
    return posixpath.normpath(posixpath.join(posixpath.dirname(page_rel), s))


def config_prefixes(web_config: str | None) -> dict[str, dict]:
    """Tag prefixes registered for every page in web.config <system.web><pages><controls>."""
    out: dict[str, dict] = {}
    if not web_config:
        return out
    try:
        root = ET.fromstring(web_config.lstrip("﻿"))
    except ET.ParseError:
        return out
    for add in root.iter("add"):
        a = _lower_keys(add.attrib)
        if a.get("tagprefix"):
            out[a["tagprefix"].lower()] = a
    return out


def read_site(project_dir: Path) -> dict:
    """Every page, user control and master page of one project: {pages: {rel: model}, prefixes, order, notes}."""
    project_dir = Path(project_dir)
    cfg = next((project_dir / n for n in ("Web.config", "web.config") if (project_dir / n).is_file()), None)
    prefixes = config_prefixes(cfg.read_text(encoding="utf-8-sig", errors="replace") if cfg else None)
    pages: dict[str, dict] = {}
    for dirpath, dirs, names in os.walk(project_dir):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
        for nm in names:
            if nm.lower().endswith(MARKUP_EXT):
                full = Path(dirpath) / nm
                rel = full.relative_to(project_dir).as_posix()
                pages[rel] = page_model(rel, full.read_text(encoding="utf-8-sig", errors="replace"), prefixes)
    lower = {k.lower(): k for k in pages}
    notes: list[str] = []
    for rel, m in pages.items():
        if m["master"]:
            target = resolve(rel, m["master"])
            m["master_path"] = lower.get((target or "").lower())
            if not m["master_path"]:
                notes.append(f"{rel}: master page {m['master']} not found.")
        else:
            m["master_path"] = None
        for uc in m["user_controls"]:
            target = resolve(rel, uc["src"])
            uc["path"] = lower.get((target or "").lower())
        cfg_ucs = {k: v for k, v in prefixes.items() if v.get("src")}
        for uc in m["user_controls"]:
            if not uc["path"]:
                reg = cfg_ucs.get(uc["tag"].split(":")[0].lower())
                uc["path"] = lower.get((resolve("", reg.get("src")) or "").lower()) if reg else None
        # the master chain, outermost last
        chain, seen, cur = [], set(), m.get("master_path")
        while cur and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = pages.get(cur, {}).get("master") and resolve(cur, pages[cur]["master"])
            cur = lower.get((cur or "").lower())
        m["master_chain"] = chain
        if m["kind"] == "page" and m["master_path"]:
            ph = set(pages[m["master_path"]]["placeholders"]) if m["master_path"] in pages else set()
            for c in m["contents"]:
                if ph and c["placeholder"] not in ph:
                    notes.append(f"{rel}: content for {c['placeholder']}, which {m['master_path']} does not have.")
    return {"pages": pages, "prefixes": prefixes, "notes": notes}
