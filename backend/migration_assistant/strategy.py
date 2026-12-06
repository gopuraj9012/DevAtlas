"""Step 1.4: the migration strategy and recipe for each project, with the reasons, from its readiness and its place in
the dependency graph. Rules, not AI: every recommendation says which facts it rests on, and maintainers can override it.

  in_place   port the project itself to .NET 10 (libraries, services, MVC and Web API apps that score well)
  strangler  build the .NET 10 app beside the old one behind YARP and move routes over one at a time
  rebuild    no upgrade path: rebuild on new technology (classic ASP, Remoting, COM+, Workflow)
  done       already on modern .NET
"""
from __future__ import annotations

RECIPES = {
    "classic_asp": {"label": "Classic ASP to Razor Pages", "target": "Razor Pages (or Blazor SSR), Dapper or EF Core", "automated": "25-35%"},
    "webforms": {"label": "Web Forms to Razor Pages / Blazor", "target": "Razor Pages for forms-heavy pages, Blazor for rich UI", "automated": "30-40%"},
    "mvc": {"label": "ASP.NET MVC 5 to ASP.NET Core MVC", "target": "ASP.NET Core MVC on .NET 10", "automated": "70-80%"},
    "webapi": {"label": "Web API 2 to ASP.NET Core", "target": "ASP.NET Core controllers or minimal APIs", "automated": "75-85%"},
    "wcf": {"label": "WCF to CoreWCF (or gRPC/REST)", "target": "CoreWCF keeping the contracts; gRPC or REST for new clients", "automated": "50-60%"},
    "worker": {"label": "Windows service to Worker Service", "target": "Worker Service with UseWindowsService", "automated": "80-90%"},
    "console": {"label": "Console app to .NET 10", "target": "Console app on net10.0", "automated": "85-95%"},
    "desktop": {"label": "WinForms / WPF to .NET 10 Desktop", "target": "Same UI framework on net10.0-windows", "automated": "70-85%"},
    "library": {"label": "Class library to netstandard2.0 / net10.0", "target": "Multi-target netstandard2.0 first, then net10.0", "automated": "85-95%"},
    "modern": {"label": "Already modern", "target": "Stay current (.NET 10 LTS)", "automated": "-"},
}
KIND_RECIPE = {
    "Classic ASP site": "classic_asp", "Web Forms app": "webforms", "ASP.NET MVC 5 app": "mvc", "ASP.NET Web API 2": "webapi", "WCF service": "wcf",
    "Windows service": "worker", "Console app": "console", "Windows Forms app": "desktop", "WPF app": "desktop", "Class library": "library",
}
REDESIGN = {"remoting", "com-plus", "workflow", "wse"}


def recommend(project: dict, node: dict | None = None) -> dict:
    """One project's strategy. `project` is a readiness project, `node` its dependency-graph node (optional)."""
    ids = {f["id"] for f in project.get("findings", [])}
    reasons: list[str] = []
    prereqs: list[str] = []
    if project.get("framework_family") == "modern":
        return {"strategy": "done", "recipe": "modern", **RECIPES["modern"], "reasons": ["Already targets modern .NET."], "prerequisites": [], "confidence": "high"}
    recipe = KIND_RECIPE.get(project.get("kind") or "", "library")
    lines = project.get("lines") or 0
    score = project.get("score") or 0
    if "clr2" in ids:
        prereqs.append("Retarget to .NET Framework 4.8 first (it targets 2.0/3.5).")
    if "project-format" in ids:
        prereqs.append("Convert to an SDK-style project file.")
    if recipe == "library" and "System.Web" in project.get("categories", []):
        prereqs.append("Move the System.Web code out of this library so other projects can share it on .NET 10.")

    if recipe == "classic_asp":
        strategy = "rebuild"
        reasons.append("Classic ASP has no upgrade path; each page is rebuilt. Running old and new side by side behind YARP keeps the site live.")
    elif ids & REDESIGN:
        strategy = "rebuild"
        reasons.append("Uses " + ", ".join(sorted(i.replace("-", " ") for i in ids & REDESIGN)) + ", which have no .NET 10 equivalent and need a redesign.")
    elif recipe == "webforms":
        strategy = "strangler"
        reasons.append("Web Forms pages are rebuilt one at a time behind YARP, so users keep the old pages until each new one passes parity.")
    elif recipe == "wcf":
        strategy = "strangler"
        reasons.append("CoreWCF keeps the existing contracts, so clients can move over endpoint by endpoint.")
    elif recipe in ("mvc", "webapi"):
        if score >= 65 and lines <= 30000:
            strategy = "in_place"
            reasons.append(f"Scores {score} and has {lines:,} lines: small and mechanical enough to port in one go.")
        else:
            strategy = "strangler"
            reasons.append(f"Scores {score} with {lines:,} lines: move it route by route behind YARP to keep each release small.")
    else:
        strategy = "in_place"
        reasons.append("Libraries, services and console or desktop apps are ported in place; nothing user-facing has to run side by side.")
    if node:
        if node.get("in_cycle"):
            reasons.append("It is in a reference cycle, so it moves in the same wave as the other projects in the cycle.")
        if node.get("dependents_total"):
            reasons.append(f"{node['dependents_total']} project{'s' if node['dependents_total'] != 1 else ''} depend on it, so it should move early.")
        if node.get("blocked_by"):
            reasons.append(f"Waits for {len(node['blocked_by'])} .NET Framework project{'s' if len(node['blocked_by']) != 1 else ''} it depends on.")
    confidence = "high" if recipe in ("library", "console", "worker", "classic_asp") or strategy == "rebuild" else "medium"
    return {"strategy": strategy, "recipe": recipe, **RECIPES[recipe], "reasons": reasons, "prerequisites": prereqs, "confidence": confidence}
