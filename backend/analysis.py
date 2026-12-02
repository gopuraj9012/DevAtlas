"""Analyse a codebase without saving anything.

`run_analysis` produces everything the import would show (projects, risk
signals, the docs it would generate, the full code map with callers, calls,
front-end callers and views) purely in memory.

Results are parked in a small in-process cache for 30 minutes so the person
can download the PDF report, or (signed in, maintainers only) confirm and save
it to the knowledge base without uploading again. Nothing here touches MongoDB.
Restarting the API clears the cache.
"""
from __future__ import annotations

import secrets
import threading
import time
from collections import defaultdict, deque

from code_index import _short, methods_block
from roslyn import code_index_for
from ingest import analyze_upload

TTL_SECONDS = 30 * 60
MAX_ENTRIES = 30
MAX_PER_OWNER = 3

# Public quick analysis (no sign-in) is for small applications only
PUBLIC_MAX_FILES = 400
PUBLIC_MAX_CHARS = 4_000_000
PUBLIC_MAX_ZIP_BYTES = 5 * 1024 * 1024
PUBLIC_RATE = 10            # analyses
PUBLIC_WINDOW = 60 * 60     # per hour, per client address

_cache: dict[str, dict] = {}
_lock = threading.Lock()
_hits: dict[str, deque] = defaultdict(deque)


class AnalysisError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def run_analysis(files: list[dict], name: str | None = None, model: dict | None = None) -> dict:
    if not files:
        raise AnalysisError(400, "No files were sent. Pick a folder or zip that contains a .NET solution.")
    base = analyze_upload(files)
    if not base["projects"]:
        raise AnalysisError(422, "No .NET projects (.csproj) were found in those files.")
    code = code_index_for(files, model=model)
    solution = base["stats"]["solutions"][0].rsplit(".", 1)[0] if base["stats"]["solutions"] else None
    label = name or solution or base["projects"][0]["name"]
    types = sorted(code["types"], key=lambda t: (t["layer"], t["name"]))
    return {
        "name": label,
        "stats": base["stats"],
        "findings": base["findings"],
        "truncated": base["truncated"],
        "projects": [{k: p.get(k) for k in ("slug", "name", "system", "framework", "stack", "packages")} for p in base["projects"]],
        "engine": code["stats"].get("engine"),
        "engine_note": code["stats"].get("engine_note"),
        "docs_preview": [{"title": a["title"], "section": a["section"]} for a in base["articles"]] + [{"title": f"{label}: code map", "section": "architecture"}],
        "code": {
            "stats": code["stats"],
            "classes": [{
                "id": t["id"], "name": t["name"], "kind": t["kind"], "layer": t["layer"], "namespace": t["namespace"], "file": t["file"],
                "bases": t["bases"], "dependencies": [d.rsplit(".", 1)[-1] for d in t["dependencies"]], "used_by": [u.rsplit(".", 1)[-1] for u in t["used_by"]],
                "methods": sum(1 for m in t["members"] if m["kind"] in ("method", "constructor")),
                "properties": [{"name": m["name"], "type": m.get("type", "")} for m in t["members"] if m["kind"] == "property"],
            } for t in types],
            "methods_block": methods_block(code, None),
            "entry_summary": code.get("entry_summary"),
            "migration": code.get("migration"),
            "deps": code.get("deps"),
            "db_summary": (code.get("db") or {}).get("summary"),
            "db_objects": [{k: o.get(k) for k in ("kind", "schema", "name", "database", "file", "line", "sources", "defined", "counts", "parameters", "returns", "reads", "writes", "execs", "columns", "foreign_keys", "entities", "called_by_procedures")}
                           | {"used_by": o.get("used_by", [])[:20], "via_procedures": o.get("via_procedures", [])[:20]}
                           for o in (code.get("db") or {}).get("objects", [])][:800],
            "entries": [{k: e.get(k) for k in ("kind", "group", "label", "verbs", "routes", "file", "line", "project", "auth", "csrf", "trigger", "schedule")}
                        for e in code.get("entries", [])][:1500],
            "views": [{
                "path": v["path"], "kind": v["kind"], "layout": (v.get("layout_resolved") or v.get("layout") or None),
                "rendered_by": [r["label"] for r in v.get("rendered_by", [])],
                "links": [{"kind": ln["kind"], "what": ln.get("url") or (f"{ln.get('controller') or ''}/{ln.get('action')}" if ln.get("action") else ln.get("method") or ln.get("page") or ""),
                           "targets": [_short(t) for t in ln.get("targets", [])] or ([ln["view_target"].rsplit("/", 1)[-1]] if ln.get("view_target") else []),
                           "line": ln["line"]} for ln in v.get("links", [])][:60],
                "events": [{"control": e["control"] or e["control_type"], "event": e["event"], "handler": e["handler"]} for e in v.get("events", [])],
            } for v in sorted(code["views"], key=lambda v: v["path"]) if v["kind"] != "viewimports"],
        },
    }


# ---------------------------------------------------------------- cache

def _purge(now: float) -> None:
    for k in [k for k, v in _cache.items() if v["expires"] < now]:
        _cache.pop(k, None)


def remember(result: dict, owner: str | None, files: list[dict] | None = None, source: dict | None = None, target: str | None = None) -> dict:
    """Park an analysis. Public analyses (owner None) never keep the files: they cannot be saved."""
    now = time.time()
    with _lock:
        _purge(now)
        mine = sorted((v for v in _cache.values() if v["owner"] == owner), key=lambda v: v["created"])
        while len(mine) >= MAX_PER_OWNER:
            _cache.pop(mine.pop(0)["id"], None)
        while len(_cache) >= MAX_ENTRIES:
            oldest = min(_cache.values(), key=lambda v: v["created"])
            _cache.pop(oldest["id"], None)
        aid = secrets.token_urlsafe(16)
        _cache[aid] = {"id": aid, "owner": owner, "created": now, "expires": now + TTL_SECONDS, "result": result,
                       "files": files if owner else None, "source": source, "target": target}
        return _cache[aid]


def recall(aid: str, owner: str | None) -> dict:
    with _lock:
        _purge(time.time())
        entry = _cache.get(aid)
    if entry is None or entry["owner"] != owner:
        raise AnalysisError(404, "That analysis has expired or does not exist. Run it again.")
    return entry


def forget(aid: str) -> None:
    with _lock:
        _cache.pop(aid, None)


def envelope(entry: dict, can_save: bool) -> dict:
    return {"analysis_id": entry["id"], "expires_in": int(entry["expires"] - time.time()), "saved": False, "can_save": can_save,
            "source": entry.get("source"), "target": entry.get("target"), "result": entry["result"]}


# ---------------------------------------------------------------- public limits

def check_public_rate(client: str) -> None:
    now = time.time()
    with _lock:
        q = _hits[client]
        while q and q[0] < now - PUBLIC_WINDOW:
            q.popleft()
        if len(q) >= PUBLIC_RATE:
            raise AnalysisError(429, f"Quick analysis is limited to {PUBLIC_RATE} runs an hour. Sign in for more, or try again later.")
        q.append(now)


def check_public_size(files: list[dict]) -> None:
    if len(files) > PUBLIC_MAX_FILES or sum(len(f.get("content", "")) for f in files) > PUBLIC_MAX_CHARS:
        raise AnalysisError(413, f"Quick analysis without signing in is for small applications (up to {PUBLIC_MAX_FILES} source files, about 4 MB). "
                                 "Sign in to analyse a larger codebase.")
