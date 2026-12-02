"""Project dependency graph and build order, for planning migration waves.

Nodes: every .csproj/.vbproj (plus each classic ASP site). Edges: A depends on B when A has a ProjectReference to B, or an
assembly Reference (usually with a HintPath to a bin folder) whose name is B's assembly. The second kind is worth fixing
early: the build order is hidden and the referenced DLL can be stale.

Layers give the build and migration order: layer 0 depends on nothing in this code, layer n only on lower layers. Projects
that depend on each other (a cycle) are kept together in one layer and flagged, because they have to move in the same wave.
"""
from __future__ import annotations

import posixpath
import re
from collections import defaultdict

MAX_NODES = 2000


def _norm(path: str) -> str:
    return posixpath.normpath(path.replace("\\", "/")).lstrip("./")


def _sccs(nodes: list[str], edges: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan's strongly connected components, iterative (deep graphs must not hit the recursion limit)."""
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work = [(root, iter(sorted(edges.get(root, ()))))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on.add(nxt)
                    work.append((nxt, iter(sorted(edges.get(nxt, ())))))
                elif nxt in on:
                    low[v] = min(low[v], index[nxt])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(sorted(comp))
    return out


def build_dependency_graph(files: list[dict], readiness: list[dict] | None = None) -> dict:
    projects = [f for f in files if f["path"].lower().endswith((".csproj", ".vbproj"))][:MAX_NODES]
    by_path = {_norm(f["path"]).lower(): _norm(f["path"]) for f in projects}
    by_file = defaultdict(list)
    for p in by_path.values():
        by_file[posixpath.basename(p).lower()].append(p)
    ready = {r["path"]: r for r in (readiness or [])}

    nodes: dict[str, dict] = {}
    asm_to_node: dict[str, str] = {}
    raw_refs: dict[str, list] = {}
    for f in projects:
        path = _norm(f["path"])
        text = f["content"]
        asm = re.search(r"<AssemblyName>\s*([^<\s]+)\s*</AssemblyName>", text)
        name = asm.group(1) if asm else posixpath.splitext(posixpath.basename(path))[0]
        r = ready.get(path) or ready.get(f["path"]) or {}
        nodes[path] = {
            "id": path, "name": name, "kind": r.get("kind"), "framework": r.get("framework"), "family": r.get("framework_family"),
            "score": r.get("score"), "band": (r.get("band") or {}).get("id"), "effort": r.get("effort"), "lines": r.get("lines"), "solutions": [],
        }
        asm_to_node[name.lower()] = path
        asm_to_node.setdefault(posixpath.splitext(posixpath.basename(path))[0].lower(), path)
        raw_refs[path] = [("project", m.group(1)) for m in re.finditer(r"<ProjectReference\s+Include=\"([^\"]+)\"", text)] + \
                         [("assembly", m.group(1).split(",")[0].strip(), (re.search(r"<HintPath>([^<]+)</HintPath>", m.group(2) or "") or [None, None])[1])
                          for m in re.finditer(r"<Reference\s+Include=\"([^\"]+)\"\s*(?:/>|>(.*?)</Reference>)", text, re.S)]
    for r in readiness or []:
        if r.get("kind") == "Classic ASP site":
            nid = f"asp:{r['path']}"
            nodes[nid] = {"id": nid, "name": r["name"], "kind": r["kind"], "framework": r["framework"], "family": r["framework_family"], "score": r["score"],
                          "band": r["band"]["id"], "effort": r["effort"], "lines": r["lines"], "solutions": []}

    for f in files:
        if not f["path"].lower().endswith((".sln", ".slnx")):
            continue
        sdir = posixpath.dirname(_norm(f["path"]))
        sname = posixpath.basename(f["path"])
        rels = re.findall(r"^Project\([^)]*\)\s*=\s*\"[^\"]*\",\s*\"([^\"]+\.(?:cs|vb)proj)\"", f["content"], re.M) + \
            re.findall(r"<Project\s+Path=\"([^\"]+\.(?:cs|vb)proj)\"", f["content"])
        for rel in rels:
            p = by_path.get(_norm(posixpath.join(sdir, rel)).lower())
            if p and sname not in nodes[p]["solutions"]:
                nodes[p]["solutions"].append(sname)

    edges: list[dict] = []
    seen = set()
    for src, refs in raw_refs.items():
        for ref in refs:
            if ref[0] == "project":
                inc = ref[1]
                target = by_path.get(_norm(posixpath.join(posixpath.dirname(src), inc)).lower())
                if target is None:
                    cands = by_file.get(posixpath.basename(inc.replace("\\", "/")).lower(), [])
                    target = cands[0] if len(cands) == 1 else None
                kind = "project"
            else:
                target = asm_to_node.get(ref[1].lower())
                inc = ref[1] + (f" ({ref[2]})" if ref[2] else "")
                kind = "assembly"
            if target is None or target == src or (src, target) in seen:
                continue
            seen.add((src, target))
            edges.append({"from": src, "to": target, "type": kind, "evidence": inc})

    deps: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        deps[e["from"]].add(e["to"])
    order = sorted(nodes)
    comps = _sccs(order, deps)
    comp_of = {n: i for i, c in enumerate(comps) for n in c}
    # layer = longest path to a leaf, over the graph of components
    cdeps: dict[int, set[int]] = defaultdict(set)
    for a, bs in deps.items():
        for b in bs:
            if comp_of[a] != comp_of[b]:
                cdeps[comp_of[a]].add(comp_of[b])
    layer: dict[int, int] = {}

    def depth(c: int) -> int:
        stack = [(c, False)]
        while stack:
            x, done = stack.pop()
            if x in layer:
                continue
            if done:
                layer[x] = 1 + max((layer[d] for d in cdeps[x]), default=-1)
                continue
            stack.append((x, True))
            stack.extend((d, False) for d in cdeps[x] if d not in layer)
        return layer[c]

    for i in range(len(comps)):
        depth(i)
    used_by: dict[str, set[str]] = defaultdict(set)
    for a, bs in deps.items():
        for b in bs:
            used_by[b].add(a)

    def dependents(n: str) -> set[str]:
        out, todo = set(), [n]
        while todo:
            for u in used_by.get(todo.pop(), ()):
                if u not in out:
                    out.add(u)
                    todo.append(u)
        out.discard(n)   # in a cycle a project reaches itself
        return out

    cycles = [c for c in comps if len(c) > 1]
    for n, node in nodes.items():
        node["layer"] = layer[comp_of[n]]
        node["depends_on"] = sorted(deps.get(n, ()))
        node["used_by"] = sorted(used_by.get(n, ()))
        node["dependents_total"] = len(dependents(n))
        node["in_cycle"] = len(comps[comp_of[n]]) > 1
        node["shared"] = len(node["used_by"]) >= 2
        node["blocked_by"] = sorted(d for d in node["depends_on"] if nodes[d].get("family") == "framework") if node.get("family") == "framework" else []
    for e in edges:
        e["cross_framework"] = nodes[e["from"]].get("family") == "modern" and nodes[e["to"]].get("family") == "framework"
        e["in_cycle"] = comp_of[e["from"]] == comp_of[e["to"]]
    layers = defaultdict(list)
    for n in sorted(nodes.values(), key=lambda x: (x["layer"], x["name"].lower())):
        layers[n["layer"]].append(n["id"])
    summary = {
        "projects": len(nodes), "references": len(edges), "layers": len(layers), "cycles": [{"projects": c} for c in cycles],
        "shared_libraries": sum(1 for n in nodes.values() if n["shared"]), "dll_references": sum(1 for e in edges if e["type"] == "assembly"),
        "cross_framework": sum(1 for e in edges if e["cross_framework"]),
        "apps": sum(1 for n in nodes.values() if not n["used_by"] and n["depends_on"]), "isolated": sum(1 for n in nodes.values() if not n["used_by"] and not n["depends_on"]),
        "most_depended_on": [{"id": n["id"], "name": n["name"], "dependents": n["dependents_total"]}
                             for n in sorted(nodes.values(), key=lambda x: -x["dependents_total"]) if n["dependents_total"]][:5],
    }
    return {"nodes": sorted(nodes.values(), key=lambda x: (x["layer"], x["name"].lower())), "edges": edges,
            "order": [{"layer": k, "projects": v} for k, v in sorted(layers.items())], "summary": summary}
