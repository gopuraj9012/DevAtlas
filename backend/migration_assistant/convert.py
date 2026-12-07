"""Steps 2.2-2.4: project-file changes that ship on .NET Framework with no behaviour change.

  to_sdk_style   old-style .csproj -> SDK-style, still targeting net48 (or the project's framework); packages.config ->
                 PackageReference; web projects on MSBuild.SDK.SystemWeb; files the old project left out are excluded
  retarget       TargetFrameworkVersion / TargetFramework to net48 (also app.config supportedRuntime, packages.config)
  multitarget    an SDK-style library -> TargetFrameworks net48;netstandard2.0, so old and new apps can share it

Each returns the new text plus notes; the runner proves the result by building it.
"""
from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

SYSTEMWEB_SDK = "MSBuild.SDK.SystemWeb/4.0.107"
REFERENCE_ASSEMBLIES = ("Microsoft.NETFramework.ReferenceAssemblies", "1.0.3")
# MSBuild.SDK.SystemWeb imports Microsoft.WebApplication.targets, which ships with Visual Studio only; this package carries it
# so `dotnet build` works too (Visual Studio's MSBuild keeps using its own copy)
WEB_TARGETS = ("MSBuild.Microsoft.VisualStudio.Web.targets", "14.0.0.3")
WEB_GUID = "349c5851-65df-11da-9384-00065b846f21"
WPF_GUID = "60dc8134-eba5-43b8-bcc9-bb4bc16c2548"
IMPLICIT_REFS = {"system", "system.core", "system.data", "system.drawing", "system.io.compression.filesystem", "system.numerics",
                 "system.runtime.serialization", "system.xml", "system.xml.linq", "mscorlib"}   # what SDK-style net4x adds itself
KEEP_PROPS = ["RootNamespace", "AssemblyName", "OutputType", "LangVersion", "Nullable", "SignAssembly", "AssemblyOriginatorKeyFile", "ApplicationIcon",
              "StartupObject", "AutoGenerateBindingRedirects", "Prefer32Bit", "AllowUnsafeBlocks", "TreatWarningsAsErrors", "NoWarn"]
SDK_COMPILERS = ("Microsoft.CodeDom.Providers.DotNetCompilerPlatform", "Microsoft.Net.Compilers")   # MSBuild.SDK.SystemWeb brings its own
CODEDOM_VERSION = "3.6.0.0"   # assembly version of the DotNetCompilerPlatform package MSBuild.SDK.SystemWeb 4.0.107 uses
DROP_TARGETS = {"EnsureNuGetPackageBuildImports", "MvcBuildViews"}   # MvcBuildViews needs the old web targets; off by default anyway


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(el, name):
    return [c for c in el if _local(c.tag) == name]


def _text(el, name) -> str | None:
    c = next((c for c in el if _local(c.tag) == name), None)
    return c.text.strip() if c is not None and c.text else None


def tfm_of(version: str | None) -> str:
    """'v4.7.2' -> 'net472'; None (VS 2005 projects) -> 'net20'."""
    if not version:
        return "net20"
    return "net" + version.strip().lstrip("v").replace(".", "")


def is_sdk_style(text: str) -> bool:
    return bool(re.search(r"<Project\b[^>]*\bSdk\s*=", text))


def to_sdk_style(text: str, project_path: str, files_on_disk: list[str], packages_config: str | None = None, target: str | None = None) -> tuple[str, list[str]]:
    """`files_on_disk` are paths relative to the project folder ('/' separators). Returns (new project text, notes)."""
    if is_sdk_style(text):
        return text, ["Already an SDK-style project."]
    root = ET.fromstring(text.lstrip("﻿"))
    notes: list[str] = []
    props: dict[str, str] = {}
    guids = ""
    tfv = None
    for pg in _children(root, "PropertyGroup"):
        cond = pg.get("Condition")
        for c in pg:
            name = _local(c.tag)
            if name == "ProjectTypeGuids":
                guids = (c.text or "").lower()
            if name == "TargetFrameworkVersion" and not cond:
                tfv = (c.text or "").strip()
            if name in KEEP_PROPS and not cond and c.text and name not in props:
                props[name] = c.text.strip()
    web = WEB_GUID in guids
    wpf = WPF_GUID in guids
    tfm = target or tfm_of(tfv)
    refs, hint_refs, proj_refs, compile_links, compile_includes, updates, embedded, targets = [], [], [], [], set(), [], [], []
    winforms = False
    for ig in _children(root, "ItemGroup"):
        for item in ig:
            kind, inc = _local(item.tag), (item.get("Include") or "").replace("\\", "/")
            if kind == "Reference":
                name = inc.split(",")[0].strip()
                hint = _text(item, "HintPath")
                if name.lower() == "system.windows.forms":
                    winforms = True
                if hint and re.search(r"(^|/|\\)packages(/|\\)", hint, re.I):
                    continue            # comes back as a PackageReference
                if hint:
                    hint_refs.append((name, hint))
                elif name.lower() not in IMPLICIT_REFS:
                    refs.append(name)
            elif kind == "ProjectReference":
                proj_refs.append(item.get("Include"))
            elif kind == "Compile":
                if item.get("Include", "").startswith("..") or _text(item, "Link"):
                    compile_links.append((item.get("Include"), _text(item, "Link")))
                else:
                    compile_includes.add(inc.lower())
            elif kind in ("Content", "None"):
                copy = _text(item, "CopyToOutputDirectory")
                if copy:
                    updates.append((kind, item.get("Include"), copy))
            elif kind == "EmbeddedResource" and not inc.lower().endswith(".resx"):
                embedded.append(item.get("Include"))
    for t in _children(root, "Target"):
        if t.get("Name") not in DROP_TARGETS:
            xml = ET.tostring(t, encoding="unicode")
            targets.append(re.sub(r'\s+xmlns(?::\w+)?="http://schemas\.microsoft\.com/developer/msbuild/2003"', "", xml).replace("ns0:", ""))
            notes.append(f"Kept custom target '{t.get('Name')}'; check it still applies.")
    removes = sorted(f for f in files_on_disk if f.lower().endswith(".cs") and f.lower() not in compile_includes and not re.match(r"^(bin|obj)/", f, re.I))
    packages = []
    if packages_config:
        for m in re.finditer(r"<package\b([^>]*)/?>", packages_config):
            a = dict(re.findall(r"(\w+)\s*=\s*\"([^\"]*)\"", m.group(1)))
            if a.get("id"):
                packages.append((a["id"], a.get("version", ""), a.get("developmentDependency") == "true"))

    if web:   # the SDK adds the Roslyn CodeDom provider itself; two versions break the build or the site at run time
        dropped = [i for i, _, _ in packages if i in SDK_COMPILERS]
        packages = [x for x in packages if x[0] not in SDK_COMPILERS]
        if dropped:
            notes.append(f"{', '.join(dropped)} left to {SYSTEMWEB_SDK}, which brings its own; Web.config <system.codedom> moved to version {CODEDOM_VERSION}.")
    sdk = SYSTEMWEB_SDK if web else ("Microsoft.NET.Sdk.WindowsDesktop" if (wpf or winforms) and tfm.startswith("net4") else "Microsoft.NET.Sdk")
    out = [f'<Project Sdk="{sdk}">', "", "  <PropertyGroup>", f"    <TargetFramework>{tfm}</TargetFramework>"]
    for k in KEEP_PROPS:
        if k in props and not (k == "OutputType" and props[k] == "Library"):
            out.append(f"    <{k}>{escape(props[k])}</{k}>")
    if any(f.lower() == "properties/assemblyinfo.cs" for f in files_on_disk):
        out.append("    <GenerateAssemblyInfo>false</GenerateAssemblyInfo>")
    if web:
        out.append("    <GeneratedBindingRedirectsAction>Overwrite</GeneratedBindingRedirectsAction>")   # keep Web.config binding redirects in step with the packages
        out.append("    <WebApplicationsTargetPath Condition=\"'$(MSBuildRuntimeType)' == 'Core'\">"
                   "$(PkgMSBuild_Microsoft_VisualStudio_Web_targets)\\tools\\VSToolsPath\\WebApplications\\Microsoft.WebApplication.targets</WebApplicationsTargetPath>")
    if wpf:
        out.append("    <UseWPF>true</UseWPF>")
    if winforms:
        out.append("    <UseWindowsForms>true</UseWindowsForms>")
    out += ["  </PropertyGroup>", ""]

    def group(lines):
        if lines:
            out.extend(["  <ItemGroup>"] + lines + ["  </ItemGroup>", ""])

    pkg_lines = [f"    <PackageReference Include={quoteattr(i)} Version={quoteattr(v)}" + (' PrivateAssets="all" />' if dev else " />") for i, v, dev in packages]
    pkg_lines.append(f'    <PackageReference Include="{REFERENCE_ASSEMBLIES[0]}" Version="{REFERENCE_ASSEMBLIES[1]}" PrivateAssets="all" />')
    if web:
        pkg_lines.append(f'    <PackageReference Include="{WEB_TARGETS[0]}" Version="{WEB_TARGETS[1]}" GeneratePathProperty="true" PrivateAssets="all" />')
    group(pkg_lines)
    group([f"    <ProjectReference Include={quoteattr(p)} />" for p in proj_refs])
    group([f"    <Reference Include={quoteattr(r)} />" for r in sorted(set(refs))] +
          [f"    <Reference Include={quoteattr(n)}>\n      <HintPath>{escape(h)}</HintPath>\n    </Reference>" for n, h in hint_refs])
    group([f"    <Compile Include={quoteattr(i)}" + (f" Link={quoteattr(link)}" if link else "") + " />" for i, link in compile_links] +
          [f"    <Compile Remove={quoteattr(f.replace('/', chr(92)))} />" for f in removes])
    group([f"    <{k} Update={quoteattr(i)} CopyToOutputDirectory={quoteattr(c)} />" for k, i, c in updates] +
          [f"    <EmbeddedResource Include={quoteattr(e)} />" for e in embedded])
    for t in targets:
        out += ["  " + t, ""]
    out.append("</Project>")
    if removes:
        notes.append(f"{len(removes)} .cs file(s) on disk were not in the old project; excluded with <Compile Remove> to keep the build the same.")
    if web:
        notes.append(f"Web project moved to {SYSTEMWEB_SDK} (SDK-style ASP.NET on .NET Framework).")
    if packages:
        notes.append(f"{len(packages)} packages moved from packages.config to PackageReference (packages.config removed).")
    return "\n".join(out) + "\n", notes


def codedom_config(text: str) -> tuple[str, bool]:
    """Web.config: point <system.codedom> at the CodeDom provider version MSBuild.SDK.SystemWeb ships."""
    new = re.sub(r"(Microsoft\.CodeDom\.Providers\.DotNetCompilerPlatform,\s*Version=)[\d.]+", rf"\g<1>{CODEDOM_VERSION}", text)
    return new, new != text


def retarget(text: str, target: str = "net48") -> tuple[str, bool]:
    """Point a project at .NET Framework 4.8."""
    version = "v" + ".".join(target[3:])          # net48 -> v4.8
    new = re.sub(r"<TargetFrameworkVersion>\s*v[\d.]+\s*</TargetFrameworkVersion>", f"<TargetFrameworkVersion>{version}</TargetFrameworkVersion>", text)
    if not is_sdk_style(new) and "<TargetFrameworkVersion>" not in new:
        new = re.sub(r"(<PropertyGroup>)", rf"\1\n    <TargetFrameworkVersion>{version}</TargetFrameworkVersion>", new, count=1)
    new = re.sub(r"<TargetFramework>\s*net(?:20|35|40|45|451|452|46|461|462|47|471|472)\s*</TargetFramework>", f"<TargetFramework>{target}</TargetFramework>", new)
    new = re.sub(r'ToolsVersion="(?:2\.0|3\.5|4\.0)"', 'ToolsVersion="15.0"', new)
    return new, new != text


def retarget_config(text: str) -> tuple[str, bool]:
    """app.config / web.config: run on the 4.x runtime."""
    new = re.sub(r'<supportedRuntime\s+version="v2\.0\.50727"\s*/>', '<supportedRuntime version="v4.0" sku=".NETFramework,Version=v4.8" />', text)
    new = re.sub(r'(<compilation\b[^>]*\btargetFramework=")[\d.]+(")', r"\g<1>4.8\2", new)
    new = re.sub(r'(<httpRuntime\b[^>]*\btargetFramework=")[\d.]+(")', r"\g<1>4.8\2", new)
    return new, new != text


def retarget_packages_config(text: str) -> tuple[str, bool]:
    new = re.sub(r'targetFramework="net\d+"', 'targetFramework="net48"', text)
    return new, new != text


def multitarget(text: str) -> tuple[str, bool]:
    """SDK-style library: build for net48 and netstandard2.0."""
    if not is_sdk_style(text) or "<TargetFrameworks>" in text or re.search(r"<OutputType>\s*(Exe|WinExe)\s*</OutputType>", text):
        return text, False
    new = re.sub(r"<TargetFramework>\s*(net4\d+)\s*</TargetFramework>", r"<TargetFrameworks>\1;netstandard2.0</TargetFrameworks>", text)
    return new, new != text


def project_dir_files(root_dir: str, project_rel: str, all_files: list[str]) -> list[str]:
    """Files (relative to the project folder) under the project folder, from a list relative to the repo root."""
    d = posixpath.dirname(project_rel)
    pre = d + "/" if d else ""
    return [f[len(pre):] for f in all_files if f.startswith(pre)]
