"""Phase 4.6: System.Web adapters, so the old and the new app share session state and sign-in while both run behind the gateway.

The new app (.NET 10) gets Microsoft.AspNetCore.SystemWebAdapters.CoreServices: the adapters are always on (System.Web-style
HttpContext for code that still needs it), session uses the app's own session store until `RemoteApp:ApiKey` is set; then
session and authentication come from the old app (remote session and remote authentication clients).
The old app gets Microsoft.AspNetCore.SystemWebAdapters.FrameworkServices on the migration branch: the remote app server,
session server and authentication server in Global.asax, and the adapter module in Web.config. Session keys found in the old
code are registered on both sides with the JSON serializer. The shared API key is configuration, never written to files.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import net10, recorder

VERSION = "2.3.0"
CORE_PACKAGE = "Microsoft.AspNetCore.SystemWebAdapters.CoreServices"
FRAMEWORK_PACKAGE = "Microsoft.AspNetCore.SystemWebAdapters.FrameworkServices"
MARK = "DevAtlas (phase 4.6)"
SESSION_RX = re.compile(r"""\bSession\s*(?:\[\s*"([^"\\]{1,100})"\s*\]|\.(?:Add|Remove|Get|Set)\s*\(\s*"([^"\\]{1,100})")""")
MAP_RX = re.compile(r"\bapp\.Map(?:ControllerRoute|DefaultControllerRoute|Controllers|RazorPages|AreaControllerRoute)\s*\(")
WEB_KINDS = ("mvc", "web api", "web forms", "webforms", "asp.net")


def session_keys(project_dir: Path) -> list[str]:
    keys: set[str] = set()
    for f in list(project_dir.rglob("*.cs")) + list(project_dir.rglob("*.cshtml")) + list(project_dir.rglob("*.aspx")) + list(project_dir.rglob("*.vbhtml")):
        rel = f.relative_to(project_dir).as_posix()
        if "/bin/" in f"/{rel}" or "/obj/" in f"/{rel}" or rel.startswith(net10.OUT_DIR + "/"):
            continue
        try:
            text = f.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for m in SESSION_RX.finditer(text):
            keys.add(m.group(1) or m.group(2))
    return sorted(keys)[:200]


def _register(keys: list[str], indent: str) -> str:
    if not keys:
        return f"{indent}// Register each session key the apps share, with its type: options.RegisterKey<int>(\"CartCount\");\n"
    lines = [f"{indent}// Session keys found in the old code. Check each type: it must match what the old app stores.\n"]
    lines += [f"{indent}options.RegisterKey<string>(\"{k}\");\n" for k in keys]
    return "".join(lines)


def _add_package(csproj: Path, name: str) -> bool:
    text = csproj.read_text(encoding="utf-8-sig")
    if name in text:
        return False
    line = f'    <PackageReference Include="{name}" Version="{VERSION}" />\n'
    m = re.search(r"(<ItemGroup>\s*\n)(\s*<PackageReference )", text)
    if m:
        text = text[:m.start(2)] + line + text[m.start(2):]
    else:
        text = text.replace("</Project>", f"  <ItemGroup>\n{line}  </ItemGroup>\n\n</Project>", 1)
    csproj.write_text(text, encoding="utf-8", newline="\n")
    return True


def _add_using(text: str, ns: str) -> str:
    if re.search(rf"^using {re.escape(ns)};", text, re.M):
        return text
    m = re.search(r"^using [^\n]+\n(?!using )", text, re.M)
    if m:
        return text[:m.end()] + f"using {ns};\n" + text[m.end():]
    first = re.search(r"^(?!//)\S", text, re.M)
    pos = first.start() if first else 0
    return text[:pos] + f"using {ns};\n" + text[pos:]


def _statement_end(text: str, open_paren: int) -> int | None:
    """Index just after the ')' that closes the call starting at open_paren, when a ';' follows it."""
    depth, i, quote = 0, open_paren, None
    while i < len(text):
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                rest = text[i + 1:]
                return i + 1 if rest.lstrip().startswith(";") else None
        i += 1
    return None


def new_program(text: str, keys: list[str]) -> tuple[str, list[str]]:
    """Add the adapters to a generated .NET 10 Program.cs. Returns (text, notes)."""
    notes: list[str] = []
    if "AddSystemWebAdapters" in text:
        return text, notes
    m = re.search(r"^([ \t]*)var\s+app\s*=\s*builder\.Build\(\)\s*;", text, re.M)
    if not m:
        return text, ["Program.cs has no `var app = builder.Build();` line; add the System.Web adapters by hand."]
    ind = m.group(1)
    block = (f"{ind}// {MARK}: System.Web adapters. Session and sign-in come from the old app once RemoteApp:Url and RemoteApp:ApiKey are set\n"
             f"{ind}// (the same key as the old app's RemoteAppApiKey; keep it in user secrets or the environment, not in appsettings.json).\n"
             f"{ind}var remoteApp = !string.IsNullOrEmpty(builder.Configuration[\"RemoteApp:ApiKey\"]);\n"
             f"{ind}var systemWeb = builder.Services.AddSystemWebAdapters()\n"
             f"{ind}    .AddJsonSessionSerializer(options =>\n"
             f"{ind}    {{\n{_register(keys, ind + '        ')}{ind}    }});\n"
             f"{ind}if (remoteApp)\n"
             f"{ind}{{\n"
             f"{ind}    systemWeb.AddRemoteAppClient(options =>\n"
             f"{ind}        {{\n"
             f"{ind}            options.RemoteAppUrl = new Uri(builder.Configuration[\"RemoteApp:Url\"] ?? throw new InvalidOperationException(\"Set RemoteApp:Url to the old app's address.\"));\n"
             f"{ind}            options.ApiKey = builder.Configuration[\"RemoteApp:ApiKey\"];\n"
             f"{ind}        }})\n"
             f"{ind}        .AddSessionClient()\n"
             f"{ind}        .AddAuthenticationClient(true);\n"
             f"{ind}}}\n"
             f"{ind}else\n"
             f"{ind}{{\n"
             f"{ind}    builder.Services.AddDistributedMemoryCache();\n"
             f"{ind}    builder.Services.AddSession();\n"
             f"{ind}    systemWeb.AddWrappedAspNetCoreSession();\n"
             f"{ind}}}\n\n")
    text = text[:m.start()] + block + text[m.start():]
    # middleware: after routing and authorization, before the endpoints
    anchors = list(re.finditer(r"^([ \t]*)app\.Use(?:Routing|Authentication|Authorization)\(\)\s*;[^\n]*\n", text, re.M))
    use = "if (!remoteApp) app.UseSession();\napp.UseSystemWebAdapters();\n"
    if anchors:
        a = anchors[-1]
        pre = a.group(1)
        text = text[:a.end()] + "".join(pre + ln + "\n" for ln in use.splitlines()) + text[a.end():]
    else:
        notes.append("No app.UseRouting()/UseAuthorization() line found: add app.UseSystemWebAdapters() after routing and authorization.")
    # session for MVC endpoints
    out, last, n = [], 0, 0
    for mm in MAP_RX.finditer(text):
        end = _statement_end(text, mm.end() - 1)
        if end is None or mm.start() < last:
            continue
        out.append(text[last:end] + ".RequireSystemWebAdapterSession()")
        last = end
        n += 1
    text = "".join(out) + text[last:]
    if not n:
        notes.append("No app.MapControllerRoute/MapControllers line found: call .RequireSystemWebAdapterSession() on the endpoints that use Session.")
    for ns in ("System", "Microsoft.AspNetCore.SystemWebAdapters"):
        text = _add_using(text, ns)
    return text, notes


def old_global(text: str, keys: list[str]) -> str | None:
    """Add the remote app server to Global.asax.cs Application_Start; None when there is no Application_Start."""
    if "AddSystemWebAdapters" in text:
        return text
    m = re.search(r"(void\s+Application_Start\s*\([^)]*\)\s*\{[^\n]*\n)", text)
    if not m:
        return None
    body_ind = re.match(r"[ \t]*", text[m.end():]).group(0) or "            "
    i = body_ind
    block = (f"{i}// {MARK}: lets the .NET 10 app use this app's session and sign-in while both run behind the gateway.\n"
             f"{i}// RemoteAppApiKey must be the same secret as the new app's RemoteApp:ApiKey; set it outside source control.\n"
             f"{i}SystemWebAdapterConfiguration.AddSystemWebAdapters(this)\n"
             f"{i}    .AddProxySupport(options => options.UseForwardedHeaders = true)\n"
             f"{i}    .AddJsonSessionSerializer(options =>\n"
             f"{i}    {{\n{_register(keys, i + '        ')}{i}    }})\n"
             f"{i}    .AddRemoteAppServer(options => options.ApiKey = ConfigurationManager.AppSettings[\"RemoteAppApiKey\"])\n"
             f"{i}    .AddSessionServer()\n"
             f"{i}    .AddAuthenticationServer();\n\n")
    text = text[:m.end()] + block + text[m.end():]
    for ns in ("System.Configuration", "Microsoft.AspNetCore.SystemWebAdapters"):
        text = _add_using(text, ns)
    return text


MODULE = ('<add name="SystemWebAdapterModule" type="Microsoft.AspNetCore.SystemWebAdapters.SystemWebAdapterModule, '
          'Microsoft.AspNetCore.SystemWebAdapters.FrameworkServices" preCondition="managedHandler" />')


def old_web_config(text: str) -> str:
    if "SystemWebAdapterModule" in text:
        text2 = text
    else:
        mod = f'<remove name="SystemWebAdapterModule" />\n      {MODULE}'
        if re.search(r"<system\.webServer>[\s\S]*?<modules[^>]*>", text):
            text2 = re.sub(r"(<system\.webServer>[\s\S]*?<modules[^>]*>)", lambda m: m.group(1) + "\n      " + mod, text, count=1)
        elif "<system.webServer>" in text:
            text2 = text.replace("<system.webServer>", f"<system.webServer>\n    <modules>\n      {mod}\n    </modules>", 1)
        else:
            text2 = text.replace("</configuration>", f"  <system.webServer>\n    <modules>\n      {mod}\n    </modules>\n  </system.webServer>\n</configuration>", 1)
    if 'key="RemoteAppApiKey"' not in text2:
        entry = '<add key="RemoteAppApiKey" value="" /><!-- DevAtlas 4.6: set per environment (the new app\'s RemoteApp:ApiKey); keep it out of source control -->'
        if re.search(r"<appSettings\s*>", text2):
            text2 = re.sub(r"(<appSettings\s*>)", lambda m: m.group(1) + "\n    " + entry, text2, count=1)
        elif re.search(r"<appSettings\s*/>", text2):
            text2 = re.sub(r"<appSettings\s*/>", f"<appSettings>\n    {entry}\n  </appSettings>", text2, count=1)
        else:
            text2 = re.sub(r"(<configuration[^>]*>)", lambda m: m.group(1) + f"\n  <appSettings>\n    {entry}\n  </appSettings>", text2, count=1)
    return text2


def add_adapters(base: Path, projects: list[dict]) -> tuple[list[str], list[str]]:
    """Returns (changed files relative to base, notes)."""
    changed, notes = [], []

    def put(path: Path, text: str) -> None:
        old = path.read_text(encoding="utf-8-sig") if path.is_file() else None
        if old != text:
            path.write_text(text, encoding="utf-8", newline="\n")
            changed.append(path.relative_to(base).as_posix())

    out = base / net10.OUT_DIR
    webs = recorder._web_projects(out) if out.is_dir() else []
    webs = [w for w in webs if w.name not in ("DevAtlas.Gateway",)]
    for p in projects:
        if not any(k in (p.get("kind") or "").lower() for k in WEB_KINDS):
            continue
        csproj = base / p["path"]
        if not csproj.is_file():
            continue
        old_dir = csproj.parent
        keys = session_keys(old_dir)
        # the new app
        new_dir = out / Path(p["path"]).parent
        prog = new_dir / "Program.cs"
        if new_dir in webs and prog.is_file():
            text, nt = new_program(prog.read_text(encoding="utf-8-sig"), keys)
            notes += [f"{prog.relative_to(base).as_posix()}: {n}" for n in nt]
            put(prog, text)
            new_csproj = next(iter(sorted(new_dir.glob("*.csproj"))), None)
            if new_csproj and _add_package(new_csproj, CORE_PACKAGE):
                changed.append(new_csproj.relative_to(base).as_posix())
        # the old app, on the migration branch
        ctext = csproj.read_text(encoding="utf-8-sig")
        if "<PackageReference" in ctext or ctext.lstrip("\ufeff").startswith("<Project Sdk"):
            if _add_package(csproj, FRAMEWORK_PACKAGE):
                changed.append(csproj.relative_to(base).as_posix())
            ctext = csproj.read_text(encoding="utf-8-sig")
            if "MSBuild.SDK.SystemWeb" in ctext and "GeneratedBindingRedirectsAction" not in ctext:
                # the adapters bring newer Microsoft.Extensions assemblies: the build writes the binding redirects into Web.config
                rel = csproj.relative_to(base).as_posix()
                csproj.write_text(re.sub(r"(<PropertyGroup>\s*\n)", r"\1    <GeneratedBindingRedirectsAction>Overwrite</GeneratedBindingRedirectsAction>\n", ctext, count=1),
                                  encoding="utf-8", newline="\n")
                if rel not in changed:
                    changed.append(rel)
            ga = old_dir / "Global.asax.cs"
            if ga.is_file():
                g = old_global(ga.read_text(encoding="utf-8-sig"), keys)
                if g is None:
                    notes.append(f"{ga.relative_to(base).as_posix()}: no Application_Start; add SystemWebAdapterConfiguration.AddSystemWebAdapters(this)… by hand.")
                else:
                    put(ga, g)
            else:
                notes.append(f"{p['path']}: no Global.asax.cs; add the remote app server by hand.")
            wc = old_dir / "Web.config"
            if wc.is_file():
                put(wc, old_web_config(wc.read_text(encoding="utf-8-sig")))
        else:
            notes.append(f"{p['path']} uses packages.config: install {FRAMEWORK_PACKAGE} {VERSION} in Visual Studio (or run the SDK-style step first), "
                         "then run this step again to add the remote app server to Global.asax and the module to Web.config.")
        notes.append(f"{p['path']}: {len(keys)} session key(s) registered on both sides{': ' + ', '.join(keys[:10]) if keys else ''}. "
                     "Check their types. Set the same secret as RemoteAppApiKey (old app) and RemoteApp:ApiKey (new app), plus RemoteApp:Url, in each environment.")
    if not changed and not notes:
        notes.append("No ASP.NET web project found: nothing to adapt.")
    return changed, notes
