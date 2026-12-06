"""Steps 1.5 and 1.6: waves and work items for a plan, from the codebase's readiness, dependency graph and entry points.

Wave 0 prepares the .NET Framework projects without changing behaviour (SDK-style projects, 4.8 retargeting,
netstandard2.0 multi-targeting). Waves 1..n convert projects leaf-first: a project never lands in an earlier wave than
something it depends on, projects in a reference cycle share a wave, and a wave is capped at about WAVE_CAP_DAYS of
effort unless one project alone is bigger. Each entry point of a converted project becomes a work item in its wave.
"""
from __future__ import annotations

import posixpath
from collections import defaultdict

from .strategy import recommend

WAVE_CAP_DAYS = 20.0
MAX_ITEMS = 2000
ENTRY_DAYS = {"webforms_page": 2.0, "classic_asp_page": 1.5, "mvc_action": 0.5, "webapi_action": 0.4, "razor_page": 0.25, "blazor_page": 0.5,
              "page_method": 0.5, "asmx_operation": 0.5, "http_handler": 0.5, "wcf_operation": 1.0, "signalr_hub": 0.5, "minimal_api": 0.25,
              "background_service": 1.0, "windows_service": 1.0, "hangfire_job": 0.5, "quartz_job": 0.5, "azure_function": 0.5}
ENTRY_GROUPS = {"web_ui", "http_api", "service", "background"}


def _project_of_entry(entry: dict, by_dir: list[tuple[str, str]], by_name: dict[str, str]) -> str | None:
    if entry.get("project") and entry["project"] in by_name:
        return by_name[entry["project"]]
    path = entry.get("file") or entry.get("view") or ""
    for d, pid in by_dir:
        if not d or path.startswith(d + "/") or path == d:
            return pid
    return None


def build(readiness: dict, deps: dict | None, entries: list[dict], db_objects: list[dict] | None = None) -> dict:
    projects = readiness.get("projects", [])
    nodes = {n["id"]: n for n in (deps or {}).get("nodes", [])}

    def node_of(p: dict) -> dict | None:
        return nodes.get(p["path"]) or nodes.get(f"asp:{p['path']}")

    strategies = {}
    for p in projects:
        strategies[p["path"]] = {"project": p["name"], "path": p["path"], "kind": p["kind"], "framework": p["framework"], "score": p["score"],
                                 "effort_days": (p.get("effort") or {}).get("days") or 0, **recommend(p, node_of(p))}

    # ---- waves: leaf-first by dependency layer, cycles kept together, capped by effort
    legacy = [p for p in projects if strategies[p["path"]]["strategy"] != "done"]
    deps_of = {p["path"]: [d for d in (node_of(p) or {}).get("depends_on", []) if d in strategies and strategies[d]["strategy"] != "done"] for p in legacy}
    cycle_of: dict[str, tuple] = {}
    for c in ((deps or {}).get("summary") or {}).get("cycles", []):
        for pid in c["projects"]:
            cycle_of[pid] = tuple(c["projects"])
    order = sorted(legacy, key=lambda p: ((node_of(p) or {}).get("layer", 0), -((node_of(p) or {}).get("dependents_total", 0)), p["name"].lower()))
    wave_of: dict[str, int] = {}
    load: dict[int, float] = defaultdict(float)
    for p in order:
        if p["path"] in wave_of:
            continue
        group = [x for x in order if x["path"] in cycle_of.get(p["path"], (p["path"],))]
        days = sum(strategies[x["path"]]["effort_days"] for x in group)
        earliest = max([wave_of[d] for x in group for d in deps_of[x["path"]] if d in wave_of] + [1])
        w = earliest
        while load[w] and load[w] + days > WAVE_CAP_DAYS:
            w += 1
        for x in group:
            wave_of[x["path"]] = w
        load[w] += days
    waves = []
    prep = [p for p in legacy if strategies[p["path"]]["prerequisites"] or not p.get("sdk_style")]
    if prep:
        waves.append({"wave": 0, "name": "Prepare on .NET Framework", "projects": [p["path"] for p in prep],
                      "days": round(sum(1.0 + (2.0 if any("4.8" in r for r in strategies[p["path"]]["prerequisites"]) else 0.0) for p in prep), 1),
                      "goal": "SDK-style projects, 4.8 retargeting and multi-targeted libraries; ships on the old framework with no behaviour change."})
    for w in sorted(set(wave_of.values())):
        members = [p for p in order if wave_of[p["path"]] == w]
        waves.append({"wave": w, "name": f"Wave {w}: " + ", ".join(p["name"] for p in members[:3]) + (f" +{len(members) - 3}" if len(members) > 3 else ""),
                      "projects": [p["path"] for p in members], "days": round(load[w], 1),
                      "goal": "Convert to .NET 10 and move the routes over." if any(strategies[p["path"]]["strategy"] != "in_place" for p in members)
                      else "Port to .NET 10 in place."})
    for path, s in strategies.items():
        s["wave"] = wave_of.get(path)

    # ---- work items
    touches: dict[str, list[str]] = defaultdict(list)       # member id or view path -> tables/procs it uses
    for o in db_objects or []:
        for u in o.get("used_by", []):
            key = u.get("member") or u.get("view")
            if key and len(touches[key]) < 12:
                touches[key].append(f"{u['kind']} {o['name']}")
    items: list[dict] = []

    def add(**kw):
        if len(items) < MAX_ITEMS:
            items.append(kw)

    for p in prep:
        s = strategies[p["path"]]
        add(title=f"Prepare {p['name']}: " + ("; ".join(s["prerequisites"]) or "SDK-style project and PackageReference"), kind="project_prep", project=p["path"],
            wave=0, strategy=s["strategy"], estimate_days=round(1.0 + (2.0 if any("4.8" in r for r in s["prerequisites"]) else 0.0), 1), recipe=s["recipe"],
            entry_id=None, detail={"prerequisites": s["prerequisites"]})
    by_dir = sorted(((posixpath.dirname(p["path"]) if p["path"].endswith(("proj")) else p["path"], p["path"]) for p in legacy), key=lambda x: len(x[0]), reverse=True)
    by_name = {p["name"]: p["path"] for p in legacy}
    entry_count: dict[str, int] = defaultdict(int)
    entry_items = []
    for e in entries:
        if e.get("group") not in ENTRY_GROUPS:
            continue
        pid = _project_of_entry(e, by_dir, by_name)
        if pid is None or pid not in wave_of:
            continue
        entry_count[pid] += 1
        route = (e.get("routes") or [""])[0]
        auth = e.get("auth") or {}
        entry_items.append(dict(
            title=f"{e['label']}" + (f" ({' '.join(e.get('verbs') or [])} {route})" if route else ""), kind="entry_point", project=pid, wave=wave_of[pid],
            strategy=strategies[pid]["strategy"], estimate_days=ENTRY_DAYS.get(e["kind"], 0.5), recipe=strategies[pid]["recipe"], entry_id=e.get("id"),
            detail={"entry_kind": e["kind"], "route": route, "verbs": e.get("verbs") or [], "auth": auth.get("status"), "auth_source": auth.get("source"),
                    "handler": e.get("handler"), "view": e.get("view"), "file": e.get("file"), "line": e.get("line"),
                    "touches": touches.get(e.get("handler") or "", []) or touches.get(e.get("view") or "", [])},
        ))
    for p in [x for x in order]:
        s = strategies[p["path"]]
        entry_days = sum(i["estimate_days"] for i in entry_items if i["project"] == p["path"])
        add(title=f"Convert {p['name']} to .NET 10 ({s['label']})", kind="project_convert", project=p["path"], wave=wave_of[p["path"]], strategy=s["strategy"],
            estimate_days=round(max(1.0, s["effort_days"] - entry_days), 1), recipe=s["recipe"], entry_id=None,
            detail={"reasons": s["reasons"], "entry_points": entry_count[p["path"]], "target": s["target"]})
    for i in entry_items:
        add(**i)
    return {"strategies": strategies, "waves": waves, "items": items,
            "summary": {"projects": len(projects), "to_migrate": len(legacy), "waves": len([w for w in waves if w["wave"] > 0]), "items": len(items),
                        "days": round(sum(i["estimate_days"] for i in items), 1), "truncated": len(items) >= MAX_ITEMS,
                        "by_strategy": {k: sum(1 for s in strategies.values() if s["strategy"] == k) for k in ("in_place", "strangler", "rebuild", "done")}}}
