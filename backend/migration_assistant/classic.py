"""Migration assistant phase 5.4: a classic ASP site translated into an ASP.NET Core (.NET 10) Razor Pages project.

Each .asp page becomes a Razor Page at its old URL (`@page "/products.asp"`) whose page model runs the translated
VBScript (vbscript.py) and returns what it wrote, with the old Response.Redirect / Response.End behaviour. Include files
are inlined where they were included, as ASP did (their functions and globals belong to each page that includes them;
the methods are marked with the include they came from). global.asa becomes GlobalAsa (Application_OnStart on the first
request, Session_OnStart on each new session). Static files go to wwwroot. COM objects other than ADODB and the
Scripting objects become an interface plus a stub under Com/, registered in Program.cs for a person to implement.

The project is compiled; a statement that does not build becomes a TODO comment, and a method whose structure does not
build becomes a stub carrying its VBScript, until the build is clean. When an owner switched AI on for the codebase, the
methods left with TODOs are sent (masked, one at a time) to the AI, and its code is kept only if it compiles.
"""
from __future__ import annotations

import json
import posixpath
import re
import shutil
from pathlib import Path

from . import ai as ai_mod
from . import net10
from . import vbscript as vbs

RUNTIME_FILE = "DevAtlas.Migration/ClassicAsp.cs"
RUNTIME_CS = (Path(__file__).parent / "runtime" / "ClassicAsp.cs").read_text(encoding="utf-8")
DAPPER = ("Dapper", "2.1.66")
SQLCLIENT = ("Microsoft.Data.SqlClient", "6.1.6")
PKCS = ("System.Security.Cryptography.Pkcs", "10.0.15")
MARK = "// DevAtlas:"
SKIP_STATIC = (".asp", ".asa", ".inc", ".config", ".cs", ".vb", ".csproj", ".vbproj", ".sln", ".dll", ".pdb")
INCLUDE_RX = re.compile(r"<!--\s*#include\s+(file|virtual)\s*=\s*\"([^\"]+)\"\s*-->", re.I)
BLOCK_RX = re.compile(r"<%(?P<code>.*?)%>|<script\b(?P<attrs>[^>]*)\brunat\s*=\s*\"?server\"?(?P<attrs2>[^>]*)>(?P<script>.*?)</script>", re.S | re.I)
LANG_RX = re.compile(r"<%@[^%]*\bLanguage\s*=\s*\"?(\w+)", re.I)
AI_SYSTEM = ("You translate one VBScript procedure of a classic ASP page into a C# method for an ASP.NET Core page model on .NET 10 that "
             "uses the DevAtlas.Migration classic ASP runtime. Reply with the complete C# method (signature and body) in one ```csharp block "
             "and nothing else. Keep the method name and parameters (all dynamic). Use only the runtime members listed.")
AI_RUNTIME = ("Runtime: every variable is `dynamic`. Operators and conversions: VB.Cat(a, b, ...), VB.Add/Sub/Mul/Div/IDiv/Mod/Neg/Pow, "
              "VB.Eq/Ne/Lt/Gt/Le/Ge (return object), VB.And/Or/Not, VB.Cond(x) for if/while conditions, VB.CStr/CInt/CDbl/CBool/CDate, VB.Index(obj, args) "
              "for arr(i)/rs(\"Field\")/dict(k), VB.SetIndex(obj, new object[]{args}, value), and VBScript built-ins as VB.Name (VB.Len, VB.Mid, "
              "VB.FormatCurrency, VB.Now() ...). Page members: Asp.Write(x), Asp.WriteLiteral(html), Asp.Request(name), Asp.Form(name), "
              "Asp.QueryString(name), Asp.Cookies(name), Asp.ServerVariables(name), Asp.Redirect(url), Asp.End(), Asp.Session[key], "
              "Asp.Application[key], Asp.MapPath(p), Asp.CreateObject(progId), Err (Number, Description, Clear(), Raise(...)). ADO: "
              "new AdoConnection(Asp) (Open, Execute(sql), Close), new AdoRecordset(Asp) (Open(sql, conn), EOF, MoveNext(), Close()), "
              "new VBDictionary(). A Function returns through `dynamic __ret`.")


def pascal(s: str) -> str:
    out = "".join(p[:1].upper() + p[1:] for p in re.split(r"[^A-Za-z0-9]+", s) if p)
    return ("P" + out) if out[:1].isdigit() else (out or "Page")


# ---------------------------------------------------------------- reading a site

def read_items(rel: str, files: dict[str, str], stack: tuple = (), notes: list | None = None) -> list[tuple]:
    """A page (or include) as ("html"|"write"|"vb", text, file, line) items, includes inlined where they appear."""
    notes = notes if notes is not None else []
    text = files.get(rel)
    if text is None:
        return []
    text = text.replace("\r\n", "\n").replace("﻿", "")
    out: list[tuple] = []

    def line_at(i: int) -> int:
        return text.count("\n", 0, i) + 1

    def html(chunk: str, start: int):
        pos = 0
        for m in INCLUDE_RX.finditer(chunk):
            if m.start() > pos:
                out.append(("html", chunk[pos:m.start()], rel, line_at(start + pos)))
            target = m.group(2).replace("\\", "/")
            inc = posixpath.normpath(target.lstrip("/") if m.group(1).lower() == "virtual" else posixpath.join(posixpath.dirname(rel), target))
            key = next((k for k in files if k.lower() == inc.lower()), None)
            if key is None:
                out.append(("vb", f"' TODO include not found: {target}", rel, line_at(start + m.start())))
                notes.append(f"{rel}: include {target} not found.")
            elif key in stack or key == rel:
                notes.append(f"{rel}: include {target} includes itself; skipped.")
            else:
                out.extend(read_items(key, files, stack + (rel,), notes))
            pos = m.end()
        if pos < len(chunk):
            out.append(("html", chunk[pos:], rel, line_at(start + pos)))

    pos = 0
    for m in BLOCK_RX.finditer(text):
        if m.start() > pos:
            html(text[pos:m.start()], pos)
        pos = m.end()
        if m.group("code") is not None:
            code = m.group("code")
            if code.startswith("@"):
                continue
            if code.lstrip().startswith("="):
                out.append(("write", code.lstrip()[1:].strip(), rel, line_at(m.start())))
                continue
            for st, ln in vbs.statements(code, line_at(m.start())):
                out.append(("vb", st, rel, ln))
        else:
            attrs = (m.group("attrs") or "") + (m.group("attrs2") or "")
            lang = re.search(r"language\s*=\s*\"?(\w+)", attrs, re.I)
            if lang and lang.group(1).lower() not in ("vbscript", "vbs"):
                out.append(("vb", f"' TODO {lang.group(1)} server script not translated", rel, line_at(m.start())))
                notes.append(f"{rel}: <script runat=server language={lang.group(1)}> is not VBScript; not translated.")
                continue
            for st, ln in vbs.statements(m.group("script"), line_at(m.start("script"))):
                out.append(("vb", st, rel, ln))
    if pos < len(text):
        html(text[pos:], pos)
    # a page's last newline before an include or a code block is kept, like ASP
    return [it for it in out if not (it[0] == "vb" and it[1].startswith("' TODO") and False)]


# ---------------------------------------------------------------- one page model

class PageOut:
    def __init__(self):
        self.lines: list[str] = []
        self.owners: list[tuple[str, int | None] | None] = []

    def add(self, text: str, owner=None):
        for piece in text.split("\n"):   # verbatim HTML strings span lines: each physical line keeps its owner
            self.lines.append(piece)
            self.owners.append(owner)

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def _commented(vb: str, indent: str) -> list[str]:
    return [f"{indent}// {x.rstrip()}" if x.strip() else f"{indent}//" for x in vb.strip("\n").split("\n")]


def _method_head(proc: vbs.Proc, cls_name: str | None) -> str:
    params = ", ".join(f"dynamic {vbs.cs_name(n)}" for n, _ in proc.params)
    if proc.kind == "Main":
        return "private void Main()"
    vis = "public" if cls_name else "private"
    ret = "dynamic" if proc.kind in ("Function", "PropertyGet") else "void"
    return f"{vis} {ret} {vbs.cs_name(proc.name)}({params})"


def page_model(ns: str, cls: str, origin: str, prog: vbs.Program, unit: vbs.Unit, drop: dict[str, set[int]], stubs: set[str],
               ai_bodies: dict[str, tuple[str, str]], kind: str = "page") -> tuple[PageOut, dict]:
    """The C# page model. drop: method key -> statement ids to leave as TODO; stubs: method keys left as stubs;
    ai_bodies: method key -> (how, C# body). Returns (out, stats {todos, methods: {key: how}})."""
    out = PageOut()
    stats = {"todos": 0, "methods": {}}
    bodies: list[tuple] = []   # (key, proc, cls, translated Emit | None, locals)

    def translate(key: str, proc: vbs.Proc, cdef: vbs.ClassDef | None):
        scope = vbs.Scope(unit, proc, cdef)
        ids = {id(it): n for n, it in enumerate(proc.body)}
        if key in stubs or key in ai_bodies:
            bodies.append((key, proc, cdef, None, scope))
            return
        em = vbs.Translator(scope, drop.get(key, set()), ids).run(proc.body)
        bodies.append((key, proc, cdef, em, scope))

    if kind == "page" or any(it[0] != "html" for it in prog.main.body):
        translate("Main", prog.main, None)
    for p in prog.procs:
        translate(p.name, p, None)
    for c in prog.classes:
        for p in c.procs:
            translate(f"{c.name}.{p.name}", p, c)
    base = "AspPageModel" if kind == "page" else "IAspGlobal"
    out.add(f"// Generated by DevAtlas Migration Assistant (phase 5.4) from {origin}. VBScript translated by rules; TODO(DevAtlas) marks what was not.")
    out.add("#pragma warning disable CS0162, CS0168, CS0169, CS0219, CS0414, CS0649, CS1998, CS8321")
    for u in ("System", "System.Collections.Generic", "Microsoft.AspNetCore.Mvc", "DevAtlas.Migration"):
        out.add(f"using {u};")
    out.add("")
    out.add(f"namespace {ns};")
    out.add("")
    out.add(f"public sealed class {cls} : {base}" if kind != "page" else f"public class {cls} : {base}")
    out.add("{")
    if kind != "page":
        out.add("    private AspContext Asp;")
        out.add("    public AspError Err { get; } = new();")
        out.add("")
    gl = sorted(set(unit.globals.values()), key=str.lower)
    if gl:
        out.add("    // VBScript page-level variables (from the page and its includes)")
        for g in gl:
            out.add(f"    private dynamic {g};")
        out.add("")
    if kind == "page":
        out.add("    public IActionResult OnGet() => Run(Main);")
        out.add("")
        out.add("    public IActionResult OnPost() => Run(Main);")
        out.add("")
    else:
        for name in ("Application_OnStart", "Session_OnStart"):
            has = any(p.name.lower() == name.lower() for p in prog.procs)
            out.add(f"    public void {name}(AspContext asp)")
            out.add("    {")
            out.add("        Asp = asp;")
            if has:
                out.add(f"        {name}();")
            out.add("    }")
            out.add("")

    def emit_method(key: str, proc: vbs.Proc, cdef, em, scope, indent: str):
        how = ai_bodies[key][0] if key in ai_bodies else "stub" if key in stubs else "rules"
        stats["methods"][key] = how
        out.add(f"{indent}{MARK} {key} from {proc.file} line {proc.line} ({how})", (key, None))
        head = _method_head(proc, cdef.name if cdef else None)
        if proc.kind in ("PropertyGet", "PropertyLet", "PropertySet") and not proc.params or proc.kind == "PropertyGet" and not proc.params:
            pass
        out.add(indent + head, (key, None))
        out.add(indent + "{", (key, None))
        inner = indent + "    "
        if how == "stub":
            stats["todos"] += 1
            out.add(f"{inner}// TODO(DevAtlas): this procedure did not translate into C# that compiles. The VBScript:", (key, None))
            for x in _commented(proc.vb, inner):
                out.add(x, (key, None))
            if proc.kind in ("Function", "PropertyGet"):
                out.add(f"{inner}return null;", (key, None))
        elif how != "rules":
            out.add(f"{inner}// AI-generated by DevAtlas ({how[4:-1] if how.endswith(')') else how}): review before merging", (key, None))
            for x in ai_bodies[key][1].strip("\n").split("\n"):
                out.add((inner + x.strip("\r")).rstrip(), (key, None))
            out.add(f"{inner}// end of AI-generated code", (key, None))
        else:
            if proc.kind in ("Function", "PropertyGet"):
                out.add(f"{inner}dynamic __ret = null;", (key, None))
            params = {n.lower() for n, _ in proc.params}
            for low, name in scope.locals.items():
                if low not in params:
                    out.add(f"{inner}dynamic {name} = null;", (key, None))
            stats["todos"] += em.todos
            pad = indent[:-4] if len(indent) > 4 else ""
            for text, sid in zip(em.lines, em.owners):
                out.add((pad + text).rstrip() if text else "", (key, sid))
            if proc.kind in ("Function", "PropertyGet"):
                out.add(f"{inner}return __ret;", (key, None))
        out.add(indent + "}", (key, None))
        out.add("")

    for key, proc, cdef, em, scope in bodies:
        if cdef is None:
            emit_method(key, proc, None, em, scope, "    ")
    for c in prog.classes:
        cname = vbs.cs_name(c.name)
        out.add(f"    {MARK} class {c.name} from {c.file} line {c.line}")
        out.add(f"    private sealed class {cname}")
        out.add("    {")
        out.add(f"        private readonly {cls} Page;")
        for n, _pub in c.fields:
            out.add(f"        public dynamic {vbs.cs_name(n)};")
        out.add("")
        init = any(p.name.lower() == "class_initialize" for p in c.procs)
        out.add(f"        public {cname}({cls} page)")
        out.add("        {")
        out.add("            Page = page;")
        if init:
            out.add("            Class_Initialize();")
        out.add("        }")
        out.add("")
        # properties: Get/Let/Set without parameters become a C# property calling get_/set_ methods
        props = {}
        for p in c.procs:
            if p.kind.startswith("Property"):
                props.setdefault(p.name, {})[p.kind] = p
        for name, kinds in props.items():
            if any(k.params for kk, k in kinds.items() if kk == "PropertyGet"):
                continue
            pn = vbs.cs_name(name)
            out.add(f"        public dynamic {pn}")
            out.add("        {")
            if "PropertyGet" in kinds:
                out.add(f"            get => PropGet_{name}();")
            setter = kinds.get("PropertyLet") or kinds.get("PropertySet")
            if setter:
                out.add(f"            set => PropSet_{name}(value);")
            out.add("        }")
            out.add("")
        for key, proc, cdef, em, scope in bodies:
            if cdef is c:
                if proc.kind.startswith("Property") and proc.name in props:
                    orig = proc.name
                    proc = vbs.Proc(("PropGet_" if proc.kind == "PropertyGet" else "PropSet_") + orig, "Function" if proc.kind == "PropertyGet" else "Sub",
                                    proc.params, proc.body, proc.file, proc.line, proc.public, proc.vb)
                    if em is not None and proc.kind == "Function":
                        em.lines = [x.replace("__ret", "__ret") for x in em.lines]
                emit_method(key, proc, cdef, em, scope, "        ")
        while out.lines and out.lines[-1] == "":
            out.lines.pop()
            out.owners.pop()
        out.add("    }")
        out.add("")
    while out.lines and out.lines[-1] == "":
        out.lines.pop()
        out.owners.pop()
    out.add("}")
    return out, stats


def com_files(ns: str, com: dict[str, dict]) -> dict[str, str]:
    files = {}
    for progid, info in sorted(com.items()):
        name = info["name"]
        methods = sorted(info["methods"])
        props = sorted(info["props"] - info["methods"])
        L = [f"// Generated by DevAtlas Migration Assistant (phase 5.4): the COM object {progid} as the old pages used it.",
             "// Implement IXxx in .NET (or call the old component through a service) and register it in Program.cs instead of the stub.",
             "using System;", "", f"namespace {ns}.Com;", "", f"public interface I{name}", "{"]
        L += [f"    dynamic {p} {{ get; set; }}" for p in props]
        L += [f"    dynamic {m}(params object[] args);" for m in methods]
        L += ["}", "", f"public class {name}Stub : I{name}", "{"]
        L += [f"    public dynamic {p} {{ get; set; }}" for p in props]
        L += [f'    public dynamic {m}(params object[] args) => throw new NotImplementedException("TODO(DevAtlas): {progid}.{m} has no .NET implementation yet.");'
              for m in methods]
        L += ["}"]
        files[f"Com/I{name}.cs"] = "\n".join(L) + "\n"
    return files


# ---------------------------------------------------------------- a site

def site_name(site_rel: str) -> str:
    return pascal(posixpath.basename(site_rel.strip("/")) or "ClassicAsp")


def _program_cs(ns: str, routes: list[tuple[str, str]], com: dict, has_global: bool) -> str:
    L = ["// Generated by DevAtlas Migration Assistant (phase 5.4) from a classic ASP site. Review before merging.", "using System;",
         "using Microsoft.AspNetCore.Builder;", "using Microsoft.Extensions.DependencyInjection;", "using Microsoft.Extensions.Hosting;", "using DevAtlas.Migration;", f"using {ns};"]
    if com:
        L.append(f"using {ns}.Com;")
    L += ["", "var builder = WebApplication.CreateBuilder(args);", ""]
    conv = "".join(f'\n    o.Conventions.AddPageRoute("{page}", "{route}");' for page, route in routes)
    L.append(f"builder.Services.AddRazorPages(o =>\n{{{conv}\n}}); // each .asp page is a Razor Page at its old URL" if conv else "builder.Services.AddRazorPages();")
    L += ["builder.Services.AddDistributedMemoryCache();",
          "builder.Services.AddSession(o => { o.IdleTimeout = TimeSpan.FromMinutes(20); o.Cookie.IsEssential = true; }); // Session(...) of the old pages",
          "builder.Services.AddSingleton<AspApplication>(); // Application(...) of the old pages"]
    if has_global:
        L.append("builder.Services.AddTransient<IAspGlobal, GlobalAsa>(); // global.asa")
    if com:
        L.append("// COM objects: replace each stub with a real implementation")
        reg = "new ComObjects()"
        for progid, info in sorted(com.items()):
            L.append(f"builder.Services.AddTransient<I{info['name']}, {info['name']}Stub>();")
            reg += f'.Add<I{info["name"]}>("{progid}")'
        L.append(f"builder.Services.AddSingleton({reg});")
    L += ["", "var app = builder.Build();", "", "app.UseStaticFiles();", "app.UseRouting();", "app.UseSession();", "app.MapRazorPages();", "", "app.Run();"]
    return "\n".join(L) + "\n"


def _csproj(assembly: str) -> str:
    pk = "".join(f'\n    <PackageReference Include="{n}" Version="{v}" />' for n, v in (DAPPER, SQLCLIENT, PKCS))
    return (f'<Project Sdk="Microsoft.NET.Sdk.Web">\n\n  <PropertyGroup>\n    <TargetFramework>net10.0</TargetFramework>\n'
            f"    <ImplicitUsings>disable</ImplicitUsings>\n    <Nullable>disable</Nullable>\n    <RootNamespace>{assembly}</RootNamespace>\n"
            f"    <AssemblyName>{assembly}</AssemblyName>\n  </PropertyGroup>\n\n  <ItemGroup>{pk}\n  </ItemGroup>\n\n</Project>\n")


def generate(site_dir: Path, site_rel: str, state: dict | None = None) -> dict:
    """Files for the new project, keyed by path in it. state: {pages: {page: {drop, stubs, ai}}} from the compile loop."""
    state = state or {}
    name = site_name(site_rel)
    ns = name
    files_text: dict[str, str] = {}
    static: list[str] = []
    for f in sorted(site_dir.rglob("*")):
        if not f.is_file() or any(part in ("bin", "obj", ".git") for part in f.relative_to(site_dir).parts):
            continue
        rel = f.relative_to(site_dir).as_posix()
        if rel.lower().endswith((".asp", ".inc", ".asa")):
            files_text[rel] = f.read_text(encoding="utf-8-sig", errors="replace")
        elif not rel.lower().endswith(SKIP_STATIC) and not rel.lower().endswith("web.config"):
            static.append(rel)
    out: dict[str, str] = {}
    notes: list[str] = []
    pages: list[dict] = []
    models: dict[str, str] = {}          # file -> page
    maps: dict[str, PageOut] = {}        # file -> lines and owners
    programs: dict[str, tuple] = {}      # page -> (program, unit)
    com: dict[str, dict] = {}
    members = dict(vbs.KNOWN_MEMBERS)
    routes: list[tuple[str, str]] = []
    total_todos = 0
    for rel in sorted(files_text):
        low = rel.lower()
        if not low.endswith((".asp", ".asa")):
            continue
        is_global = low == "global.asa"
        if low.endswith(".asa") and not is_global:
            continue
        lang = LANG_RX.search(files_text[rel])
        pst = (state.get("pages") or {}).get(rel, {})
        folder = posixpath.dirname(rel)
        stem = posixpath.splitext(posixpath.basename(rel))[0]
        pns = ns + (".Pages" + "".join("." + pascal(p) for p in folder.split("/") if p) if not is_global else "")
        cls = "GlobalAsa" if is_global else pascal(stem) + "Model"
        if lang and lang.group(1).lower() not in ("vbscript", "vbs"):
            notes.append(f"{rel}: {lang.group(1)} page; not translated (TODO).")
            items = []
        else:
            items = read_items(rel, files_text, (), notes)
        prog = vbs.structure(items)
        prog.main.file, prog.main.line = rel, 1
        if is_global:
            prog.main.body = [it for it in prog.main.body if it[0] != "html"]
        unit = vbs.Unit({p.name.lower(): p for p in prog.procs}, {c.name.lower(): c for c in prog.classes}, {}, members=members, com=com)
        model, stats = page_model(pns, cls, rel, prog, unit, {k: set(v) for k, v in (pst.get("drop") or {}).items()}, set(pst.get("stubs") or []),
                                  {k: tuple(v) for k, v in (pst.get("ai") or {}).items()}, "global" if is_global else "page")
        if lang and lang.group(1).lower() not in ("vbscript", "vbs"):
            model.lines.insert(-1, f"    // TODO(DevAtlas): this page is {lang.group(1)}, not VBScript; translate it by hand.")
            model.owners.insert(-1, None)
            stats["todos"] += 1
        notes += [f"{rel}: {n}" for n in dict.fromkeys(unit.notes)]
        total_todos += stats["todos"]
        model_file = "GlobalAsa.cs" if is_global else f"Pages/{folder + '/' if folder else ''}{stem}.cshtml.cs"
        out[model_file] = model.text()
        models[model_file] = rel
        maps[model_file] = model
        programs[rel] = (prog, unit)
        if is_global:
            continue
        route = "/" + rel
        out[f"Pages/{folder + '/' if folder else ''}{stem}.cshtml"] = f'@page "{route}"\n@model {pns}.{cls}\n@{{\n    Layout = null;\n}}\n'
        if stem.lower() in ("default", "index"):
            routes.append(("/" + (folder + "/" if folder else "") + stem, folder))
        pages.append({"page": rel, "route": route, "razor": model_file, "todos": stats["todos"], "methods": stats["methods"]})
    # one default page per folder answers the folder URL
    seen, keep = set(), []
    for page, folder in sorted(routes, key=lambda r: (r[1], not r[0].lower().endswith("/default"))):
        if folder not in seen:
            seen.add(folder)
            keep.append((page, folder))
    out["Pages/_ViewImports.cshtml"] = f"@namespace {ns}.Pages\n@using DevAtlas.Migration\n"
    out[RUNTIME_FILE] = RUNTIME_CS
    out.update(com_files(ns, com))
    out["Program.cs"] = _program_cs(ns, keep, com, "global.asa" in {k.lower() for k in files_text})
    out["appsettings.json"] = json.dumps({"Logging": {"LogLevel": {"Default": "Information", "Microsoft.AspNetCore": "Warning"}},
                                          "AllowedHosts": "*", "DevAtlas": {"Ado": {"ConnectionString": ""}}}, indent=2) + "\n"
    out[f"{name}.csproj"] = _csproj(name)
    if com:
        notes.append(f"COM objects to implement: {', '.join(sorted(com))} (interfaces and stubs in Com/).")
    return {"name": name, "files": out, "static": static, "notes": notes, "pages": pages, "models": models, "maps": maps,
            "programs": programs, "todos": total_todos, "com": sorted(com)}


def write(base: Path, site_rel: str, state: dict | None = None) -> tuple[list[str], dict, Path]:
    site_dir = base / site_rel.strip("/") if site_rel.strip("/") else base
    gen = generate(site_dir, site_rel, state)
    new_dir = base / net10.OUT_DIR / gen["name"]
    prefix = f"{net10.OUT_DIR}/{gen['name']}"
    changed = []
    for f, text in gen["files"].items():
        dest = new_dir / f
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.is_file() or dest.read_text(encoding="utf-8") != text:
            dest.write_text(text, encoding="utf-8", newline="\n")
            changed.append(f"{prefix}/{f}")
    for rel in gen["static"]:
        src, dest = site_dir / rel, new_dir / "wwwroot" / rel
        if not dest.is_file() or dest.read_bytes() != src.read_bytes():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            changed.append(f"{prefix}/wwwroot/{rel}")
    return changed, gen, new_dir / f"{gen['name']}.csproj"


def _owner(gen: dict, err: dict, new_dir: Path):
    """(page, method key, statement id) for a compiler error in a page model, else None."""
    f = err["file"]
    if f.startswith(net10.OUT_DIR + "/"):
        f = f.split("/", 2)[2] if f.count("/") >= 2 else f
    page = gen["models"].get(f)
    if not page:
        return None
    m = gen["maps"][f]
    i = err["line"] - 1
    if not 0 <= i < len(m.owners) or m.owners[i] is None:
        return None
    key, sid = m.owners[i]
    return page, key, sid


def translate_sites(base: Path, projects: list[dict], ai_cfg: dict | None = None, max_rounds: int = 8, max_ai: int = 30, builder=None):
    """Runner step `classic_asp`. Returns (changed, notes, {sites: [{site, project, build_ok, pages[], errors[], todos}], ai_usage})."""
    from .codebehind import build
    builder = builder or build
    changed: list[str] = []
    notes: list[str] = []
    report = {"sites": [], "ai_usage": {}}
    usage = report["ai_usage"]
    for p in projects:
        if p.get("kind") != "Classic ASP site":
            continue
        site_rel = p["path"].strip("/")
        site_dir = base / site_rel if site_rel else base
        if not site_dir.is_dir():
            notes.append(f"{p['path']}: not found in the branch")
            continue
        state: dict = {"pages": {}}

        def write_all():
            ch, gen, proj = write(base, site_rel, state)
            changed.extend(c for c in ch if c not in changed)
            return gen, proj

        ok, errs, gen, proj, leftover = False, [], None, None, []
        for _ in range(max_rounds):
            gen, proj = write_all()
            ok, errs, _log = builder(proj)
            if ok:
                break
            progress = False
            leftover = []
            for e in errs:
                own = _owner(gen, e, proj.parent)
                if not own:
                    leftover.append(e)
                    continue
                page, key, sid = own
                ps = state["pages"].setdefault(page, {"drop": {}, "stubs": [], "ai": {}})
                if sid is not None and sid not in ps["drop"].get(key, []):
                    ps["drop"].setdefault(key, []).append(sid)
                    progress = True
                elif sid is None and key not in ps["stubs"]:
                    ps["stubs"].append(key)
                    ps["drop"].pop(key, None)
                    progress = True
            if not progress:
                break
        # AI: methods with TODOs, only when switched on
        if ok and ai_cfg:
            tried = []
            for page, ps in list(state["pages"].items()):
                prog, unit = gen["programs"][page]
                for key in list(dict.fromkeys(ps["stubs"] + list(ps["drop"]))):
                    if len(tried) >= max_ai:
                        break
                    proc = _proc(prog, key)
                    if proc is None:
                        continue
                    body = _ai(ai_cfg, page, proc, key, unit, usage)
                    if body:
                        ps["ai"][key] = (f"AI ({usage.get('model') or ai_cfg.get('provider')})", body)
                        tried.append((page, key))
            if tried:
                gen, proj = write_all()
                ok, errs, _log = builder(proj)
                if not ok:
                    bad = {(o[0], o[1]) for o in (_owner(gen, e, proj.parent) for e in errs) if o}
                    for page, key in tried:
                        if (page, key) in bad or not bad:
                            state["pages"][page]["ai"].pop(key, None)
                    gen, proj = write_all()
                    ok, errs, _log = builder(proj)
            leftover = [] if ok else [e for e in errs if not _owner(gen, e, proj.parent)]
        if not ok and not leftover:
            leftover = errs
        todos = gen["todos"]
        methods = [m for pg in gen["pages"] for m in pg["methods"].values()]
        n_ai = sum(1 for m in methods if m.startswith("AI"))
        notes.append(f"{p['path'] or '/'}: {len(gen['pages'])} page(s) to Razor Pages in {net10.OUT_DIR}/{gen['name']}; {todos} TODO(DevAtlas) left; "
                     f"{sum(1 for m in methods if m == 'stub')} procedure stub(s), {n_ai} by AI; build {'passes' if ok else 'still fails'}.")
        notes += gen["notes"][:40]
        for e in leftover[:10]:
            notes.append(f"build error: {e['file']}({e['line']}): {e['code']} {e['message']}")
        report["sites"].append({"site": p["path"] or "/", "project": f"{net10.OUT_DIR}/{gen['name']}/{gen['name']}.csproj", "build_ok": ok,
                                "pages": [{k: v for k, v in pg.items() if k != "methods"} | {"stubs": sorted(k for k, v in pg["methods"].items() if v == "stub"),
                                                                                         "ai": sorted(k for k, v in pg["methods"].items() if v.startswith("AI"))}
                                          for pg in gen["pages"]],
                                "todos": todos, "com": gen["com"],
                                "errors": [{k: e[k] for k in ("file", "line", "code", "message")} for e in leftover[:20]]})
    if usage.get("calls"):
        notes.append(f"AI ({usage.get('model')}): {usage['calls']} call(s), {usage.get('input_tokens', 0)} input and {usage.get('output_tokens', 0)} output tokens.")
    for r in usage.get("rejected", [])[:10]:
        notes.append(f"AI answer not used: {r}")
    for e in usage.get("errors", [])[:3]:
        notes.append(f"AI: {e}")
    return changed, notes, report


def _proc(prog: vbs.Program, key: str) -> vbs.Proc | None:
    if key == "Main":
        return prog.main
    if "." in key:
        c, _, n = key.partition(".")
        cdef = next((x for x in prog.classes if x.name == c), None)
        return next((x for x in cdef.procs if x.name == n), None) if cdef else None
    return next((x for x in prog.procs if x.name == key), None)


def _ai(cfg: dict, page: str, proc: vbs.Proc, key: str, unit: vbs.Unit, usage: dict) -> str | None:
    head = _method_head(proc, "x" if "." in key else None)
    prompt = "\n".join([f"Page: {page}", AI_RUNTIME,
                        "Page-level variables (fields): " + ", ".join(sorted(set(unit.globals.values()))[:200]),
                        "Other procedures (methods): " + ", ".join(sorted(p.name for p in unit.procs.values())),
                        f"C# signature to keep: {head}", "VBScript to translate:", "```vbscript", ai_mod.mask(proc.vb), "```"])
    try:
        answer, u = ai_mod.complete(cfg, AI_SYSTEM, prompt, max_tokens=6000)
    except ai_mod.AIError as e:
        usage.setdefault("errors", []).append(str(e)[:200])
        return None
    usage["calls"] = usage.get("calls", 0) + 1
    usage["model"] = u.get("model") or usage.get("model")
    usage["input_tokens"] = usage.get("input_tokens", 0) + int(u.get("input_tokens") or 0)
    usage["output_tokens"] = usage.get("output_tokens", 0) + int(u.get("output_tokens") or 0)
    code = ai_mod.code_block(answer)
    name = vbs.cs_name(proc.name) if proc.kind != "Main" else "Main"
    m = re.search(rf"\b{re.escape(name.lstrip('@'))}\s*\([^)]*\)\s*\{{", code)
    if not m:
        return None
    depth, i = 1, m.end()
    while i < len(code) and depth:
        depth += {"{": 1, "}": -1}.get(code[i], 0)
        i += 1
    if depth:
        return None
    body = code[m.end():i - 1].strip("\n")
    risk = ai_mod.introduced_risk(proc.vb, body)
    if risk:
        usage.setdefault("rejected", []).append(f"{page} {key}: the answer {risk}, which the original code did not; left for a person.")
        return None
    return body
