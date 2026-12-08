"""/api/migration: the Migration Assistant's service.

Phase 0 serves the workspace check, a portfolio of every mapped codebase with its .NET 10 readiness, and plans with their
work items. Runs and parity results are read-only lists until the runner (phase 2) and the harness (phase 4) write them.
Reading needs a signed-in user; creating and changing plans needs a maintainer or owner; everything that changes is audited.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from bson import Binary, ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

import asyncio
import base64
import os
import re
import secrets
from pathlib import Path

import httpx

from . import ai as ai_mod
from . import characterize, gateway, integrations, parity, planner, recorder, runner, screens, workspace
from .export import ExportError, create_github_issues, to_csv
from .models import COLLECTIONS, BoardsExportIn, GenerateIn, GatewayDecisionIn, GatewayRequestIn, GatewaySwitchIn, GithubExportIn, ItemIn, JiraExportIn, ItemUpdate, ParitySettingsIn, PlanAIIn, PlanIn, PlanUpdate, PullRequestIn, RecorderRules, RecordingsIn, ReplayIn, RunIn, StrategyOverride


async def open_pr(remote, head, base, title, body):
    """The pull request call, a seam for tests."""
    return await integrations.open_pull_request(remote, head, base, title, body)


@dataclass
class Context:
    """What the service borrows from the main app (kept here so this package never imports server.py)."""
    get_db: Callable[[], Any]
    current_user: Callable[..., Awaitable[dict]]
    require_maintainer: Callable[..., Awaitable[dict]]
    audit: Callable[..., Awaitable[None]]
    get_settings: Callable[[], Awaitable[dict]]
    codebase_for: Callable[[str], Awaitable[tuple[dict, dict]]]
    now: Callable[[], Any]
    iso: Callable[[Any], str | None]
    local_roots: Callable[[], list]
    analyzer_ready: Callable[[], bool]


async def ensure_indexes(db) -> None:
    for coll, indexes in COLLECTIONS.items():
        for keys in indexes:
            await db[coll].create_index(keys)
    # a run cannot survive an API restart: mark the ones that were in flight
    await db.parity_replays.update_many({"status": {"$in": ["queued", "running"]}},
                                        {"$set": {"status": "failed", "error": "The API restarted while this replay was in progress. Start it again."}})
    await db.transformation_runs.update_many({"status": {"$in": ["queued", "running"]}},
                                             {"$set": {"status": "failed", "error": "The API restarted while this run was in progress. Discard it and run again."}})


RUN_TASKS: set = set()   # keep background runs referenced until they finish
REPLAY_PROGRESS: dict[str, dict] = {}   # replay id -> {done, total} while it runs
SCREENS_MAX = 40                          # 5.6: screenshot pairs per replay (each takes a few seconds)


def build_router(ctx: Context) -> APIRouter:
    router = APIRouter(prefix="/api/migration", dependencies=[Depends(ctx.current_user)])

    async def enabled() -> None:
        if not (await ctx.get_settings()).get("migration_assistant", True):
            raise HTTPException(403, "An owner has turned the Migration Assistant off in Admin → Settings.")

    def oid(value: str, what: str) -> ObjectId:
        try:
            return ObjectId(value)
        except (InvalidId, TypeError):
            raise HTTPException(404, f"That {what} does not exist.")

    def plan_out(p: dict, counts: dict | None = None) -> dict:
        return {
            "id": str(p["_id"]), "name": p["name"], "project": p["project"], "codebase": p["codebase"], "target_framework": p["target_framework"],
            "status": p["status"], "notes": p.get("notes"), "waves": p.get("waves", []), "strategies": list((p.get("strategies") or {}).values()),
            "generated_at": ctx.iso(p.get("generated_at")), "plan_summary": p.get("plan_summary"),
            "source_path": p.get("source_path"), "baseline": p.get("baseline"), "created_at": ctx.iso(p.get("created_at")), "created_by": p.get("created_by"),
            "updated_at": ctx.iso(p.get("updated_at")), "updated_by": p.get("updated_by"),
            "recorder": recorder.clean_rules(p.get("recorder")),
            "ai_enabled": bool(p.get("ai_enabled")), "ai_enabled_by": p.get("ai_enabled_by"),
            "counts": counts or {"items": 0, "done": 0, "runs": 0, "parity": 0, "recordings": 0},
        }

    def item_out(i: dict) -> dict:
        out = {k: v for k, v in i.items() if k not in ("_id", "plan_id")}
        out.update({"id": str(i["_id"]), "plan_id": str(i["plan_id"]), "created_at": ctx.iso(i.get("created_at")), "updated_at": ctx.iso(i.get("updated_at"))})
        return out

    async def load_plan(plan_id: str) -> dict:
        p = await ctx.get_db().migration_plans.find_one({"_id": oid(plan_id, "plan")})
        if not p:
            raise HTTPException(404, "That plan does not exist.")
        return p

    async def counts(plan_id: ObjectId) -> dict:
        db = ctx.get_db()
        return {"items": await db.migration_items.count_documents({"plan_id": plan_id}),
                "done": await db.migration_items.count_documents({"plan_id": plan_id, "status": "done"}),
                "runs": await db.transformation_runs.count_documents({"plan_id": plan_id}),
                "parity": await db.parity_results.count_documents({"plan_id": plan_id}),
                "recordings": await db.parity_recordings.count_documents({"plan_id": plan_id})}

    # ---------------------------------------------------------------- readiness of this machine

    @router.get("/status")
    async def status(user: dict = Depends(ctx.current_user)):
        s = await ctx.get_settings()
        st = workspace.status(ctx.local_roots(), ctx.analyzer_ready())
        if user["role"] not in ("maintainer", "owner"):   # engineers see readiness, not machine paths
            st = {"ready": st["ready"], "issues": [], "tools": {k: bool(v) for k, v in st["tools"].items()}}
        return {"enabled": s.get("migration_assistant", True), "target_frameworks": ["net10.0"], **st}

    # ---------------------------------------------------------------- portfolio: every mapped codebase

    @router.get("/portfolio")
    async def portfolio():
        await enabled()
        db = ctx.get_db()
        plans = {p["codebase"]: p async for p in db.migration_plans.find({"status": {"$ne": "done"}})}
        rows = []
        async for meta in db.code_meta.find({}, {"codebase": 1, "name": 1, "migration.summary": 1, "migration.projects": 1, "generated_at": 1, "stats.engine": 1}):
            mig = meta.get("migration") or {}
            s = mig.get("summary")
            project = await db.projects.find_one({"codebase": meta["codebase"]}, {"slug": 1, "name": 1})
            p = plans.get(meta["codebase"])
            rows.append({
                "codebase": meta["codebase"], "name": meta.get("name"), "project": project["slug"] if project else None,
                "mapped_at": ctx.iso(meta.get("generated_at")), "engine": (meta.get("stats") or {}).get("engine", "tree-sitter"),
                "scored": s is not None, "score": s["score"] if s else None, "band": s["band"] if s else None,
                "effort": s.get("effort") if s else None, "blockers": s["blockers"] if s else None,
                "projects": s["projects"] if s else None, "legacy_projects": s["legacy_projects"] if s else None,
                "kinds": sorted({x["kind"] for x in mig.get("projects", []) if x.get("framework_family") != "modern"}),
                "plan": {"id": str(p["_id"]), "name": p["name"], "status": p["status"]} if p else None,
            })
        rows.sort(key=lambda r: (not r["scored"], r["score"] if r["score"] is not None else 101, (r["name"] or "").lower()))
        scored = [r for r in rows if r["scored"] and r["legacy_projects"]]
        return {"codebases": rows, "summary": {
            "codebases": len(rows), "scored": sum(1 for r in rows if r["scored"]), "with_plan": sum(1 for r in rows if r["plan"]),
            "legacy_projects": sum(r["legacy_projects"] or 0 for r in rows), "blockers": sum(r["blockers"] or 0 for r in rows),
            "effort_days": [sum(r["effort"]["range"][0] for r in scored if r["effort"]), sum(r["effort"]["range"][1] for r in scored if r["effort"])],
        }}

    # ---------------------------------------------------------------- plans

    @router.get("/plans")
    async def list_plans():
        await enabled()
        db = ctx.get_db()
        return [plan_out(p, await counts(p["_id"])) async for p in db.migration_plans.find().sort("updated_at", -1)]

    @router.post("/plans")
    async def create_plan(body: PlanIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        db = ctx.get_db()
        project, meta = await ctx.codebase_for(body.project)
        if await db.migration_plans.find_one({"codebase": meta["codebase"], "status": {"$ne": "done"}}):
            raise HTTPException(409, "This codebase already has an open migration plan. Finish or close it first.")
        mig = (meta.get("migration") or {}).get("summary")
        stamp = ctx.now()
        doc = {
            "name": body.name or f"{meta['name']} to .NET 10", "project": project["slug"], "codebase": meta["codebase"],
            "target_framework": body.target_framework, "status": "draft", "notes": body.notes, "waves": [], "strategies": {},
            "baseline": {"score": mig["score"], "band": mig["band"]["label"], "effort": mig.get("effort"), "blockers": mig["blockers"], "at": ctx.iso(stamp)} if mig else None,
            "created_at": stamp, "created_by": user["name"], "updated_at": stamp, "updated_by": user["name"],
        }
        res = await db.migration_plans.insert_one(doc)
        await ctx.audit(user, "migration.plan_create", doc["name"], {"codebase": meta["codebase"], "target": body.target_framework})
        return plan_out({**doc, "_id": res.inserted_id})

    @router.get("/plans/{plan_id}")
    async def get_plan(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        return {**plan_out(p, await counts(p["_id"])), "ai_ready": ai_ready(await ctx.get_settings())}

    @router.patch("/plans/{plan_id}")
    async def update_plan(plan_id: str, body: PlanUpdate, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        changes = {k: v for k, v in body.model_dump().items() if v is not None}
        if changes:
            await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {**changes, "updated_at": ctx.now(), "updated_by": user["name"]}})
            await ctx.audit(user, "migration.plan_update", p["name"], {k: {"from": p.get(k), "to": v} for k, v in changes.items() if p.get(k) != v})
        return plan_out(await load_plan(plan_id), await counts(p["_id"]))

    @router.put("/plans/{plan_id}/ai")
    async def set_plan_ai(plan_id: str, body: PlanAIIn, user: dict = Depends(ctx.require_maintainer)):
        """5.3: AI help for this codebase's translation steps. Off by default; only an owner switches it."""
        await enabled()
        if user.get("role") != "owner":
            raise HTTPException(403, "Only an owner can switch AI on or off for a codebase.")
        p = await load_plan(plan_id)
        if bool(p.get("ai_enabled")) != body.enabled:
            await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {
                "ai_enabled": body.enabled, "ai_enabled_by": user["name"] if body.enabled else None, "updated_at": ctx.now(), "updated_by": user["name"]}})
            await ctx.audit(user, "migration.plan_ai", p["name"], {"codebase": p["codebase"], "enabled": body.enabled})
        s = await ctx.get_settings()
        return {**plan_out(await load_plan(plan_id), await counts(p["_id"])), "ai_ready": ai_ready(s)}

    def ai_ready(s: dict) -> bool:
        return bool(s.get("ai_enabled")) and ai_mod.available(s.get("ai_provider") or "anthropic")

    @router.delete("/plans/{plan_id}")
    async def delete_plan(plan_id: str, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        db = ctx.get_db()
        removed = {"items": (await db.migration_items.delete_many({"plan_id": p["_id"]})).deleted_count,
                   "runs": (await db.transformation_runs.delete_many({"plan_id": p["_id"]})).deleted_count,
                   "parity": (await db.parity_results.delete_many({"plan_id": p["_id"]})).deleted_count,
                   "recordings": (await db.parity_recordings.delete_many({"plan_id": p["_id"]})).deleted_count}
        await db.parity_replays.delete_many({"plan_id": p["_id"]})
        await db.parity_screens.delete_many({"plan_id": p["_id"]})
        await db.gateway_requests.delete_many({"plan_id": p["_id"]})
        await db.parity_sql.delete_many({"plan_id": p["_id"]})
        await db.migration_plans.delete_one({"_id": p["_id"]})
        await ctx.audit(user, "migration.plan_delete", p["name"], {"codebase": p["codebase"], **removed})
        return {"deleted": True, **removed}

    # ---------------------------------------------------------------- generate strategies, waves and work items (1.4-1.6)

    @router.post("/plans/{plan_id}/generate")
    async def generate(plan_id: str, body: GenerateIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        db = ctx.get_db()
        meta = await db.code_meta.find_one({"codebase": p["codebase"]})
        if not meta or not (meta.get("migration") or {}).get("summary"):
            raise HTTPException(409, "Re-import this codebase first: the plan is built from its readiness, dependency graph and entry points.")
        existing = await db.migration_items.count_documents({"plan_id": p["_id"], "source": "generated"})
        if existing and not body.replace:
            raise HTTPException(409, "This plan already has generated work items. Regenerate with replace to rebuild them (items already started are kept).")
        entries = await db.code_entries.find({"codebase": p["codebase"]}, {"_id": 0}).to_list(5000)
        objects = await db.code_db.find({"codebase": p["codebase"]}, {"_id": 0, "name": 1, "used_by": 1}).to_list(5000)
        result = planner.build(meta["migration"], meta.get("deps"), entries, objects)
        overrides = {v["path"]: v for v in (p.get("strategies") or {}).values() if v.get("override")}
        for path, s in result["strategies"].items():
            if path in overrides:
                s["override"], s["override_note"] = overrides[path]["override"], overrides[path].get("override_note")
        kept = 0
        if existing:
            removed = await db.migration_items.delete_many({"plan_id": p["_id"], "source": "generated", "status": "todo"})
            kept = existing - removed.deleted_count
        stamp = ctx.now()
        started = {i.get("entry_id") or i["title"] async for i in db.migration_items.find({"plan_id": p["_id"], "source": "generated"}, {"entry_id": 1, "title": 1})}
        docs = [{"plan_id": p["_id"], **i, "status": "todo", "owner": None, "notes": None, "actual_days": None, "pr_url": None, "issue_url": None, "source": "generated",
                 "created_at": stamp, "created_by": user["name"], "updated_at": stamp, "updated_by": user["name"]}
                for i in result["items"] if (i.get("entry_id") or i["title"]) not in started]
        if docs:
            await db.migration_items.insert_many(docs)
        await db.migration_plans.update_one({"_id": p["_id"]}, {"$set": {
            "strategies": {k.replace(".", "\uff0e"): v for k, v in result["strategies"].items()}, "waves": result["waves"], "plan_summary": result["summary"],
            "generated_at": stamp, "updated_at": stamp, "updated_by": user["name"],
            **({"source_path": meta["source"]["path"]} if not p.get("source_path") and (meta.get("source") or {}).get("path") else {})}})
        await ctx.audit(user, "migration.plan_generate", p["name"], {"items": len(docs), "kept": kept, "waves": result["summary"]["waves"]})
        return {**plan_out(await load_plan(plan_id), await counts(p["_id"])), "created": len(docs), "kept": kept}

    @router.put("/plans/{plan_id}/strategies")
    async def override_strategy(plan_id: str, body: StrategyOverride, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        key = body.path.replace(".", "\uff0e")
        if key not in (p.get("strategies") or {}):
            raise HTTPException(404, "That project is not in this plan. Generate the plan first.")
        before = p["strategies"][key].get("override")
        value = None if body.strategy == p["strategies"][key]["strategy"] else body.strategy
        await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {f"strategies.{key}.override": value, f"strategies.{key}.override_note": body.note,
                                                                                   "updated_at": ctx.now(), "updated_by": user["name"]}})
        await ctx.audit(user, "migration.strategy_override", p["name"], {"project": body.path, "from": before, "to": value})
        return plan_out(await load_plan(plan_id), await counts(p["_id"]))

    # ---------------------------------------------------------------- export (1.7)

    @router.get("/plans/{plan_id}/export.csv")
    async def export_csv(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        items = await ctx.get_db().migration_items.find({"plan_id": p["_id"]}).sort([("wave", 1), ("kind", 1), ("created_at", 1)]).to_list(5000)
        name = "".join(c if c.isalnum() else "-" for c in p["codebase"]).strip("-") or "plan"
        return Response(to_csv(p, items), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}-migration-backlog.csv"'})

    async def _export(plan_id: str, body, user: dict, action: str, target: dict, create):
        """Shared by the GitHub, Jira and Azure Boards exports: items without an issue yet, in wave order; links are stored so a second export skips them."""
        await enabled()
        p = await load_plan(plan_id)
        db = ctx.get_db()
        flt = {"plan_id": p["_id"], "issue_url": None}
        if body.waves:
            flt["wave"] = {"$in": body.waves}
        if body.statuses:
            flt["status"] = {"$in": body.statuses}
        items = await db.migration_items.find(flt).sort([("wave", 1), ("kind", 1), ("created_at", 1)]).to_list(body.limit)
        if not items:
            return {"created": 0, "skipped": 0, "issues": [], "error": None}
        try:
            created, err = await create(p, items)
        except ExportError as e:
            raise HTTPException(e.status, e.detail)
        for item, url in created:
            await db.migration_items.update_one({"_id": item["_id"]}, {"$set": {"issue_url": url, "updated_at": ctx.now(), "updated_by": user["name"]}})
        await ctx.audit(user, action, p["name"], {**target, "created": len(created), "error": err.detail if err else None})
        return {"created": len(created), "skipped": len(items) - len(created), "issues": [u for _, u in created][:50], "error": err.detail if err else None}

    @router.post("/plans/{plan_id}/export/github")
    async def export_github(plan_id: str, body: GithubExportIn, user: dict = Depends(ctx.require_maintainer)):
        return await _export(plan_id, body, user, "migration.export_github", {"repo": body.repo},
                             lambda p, items: create_github_issues(body.repo, p, items, body.labels))

    @router.post("/plans/{plan_id}/export/jira")
    async def export_jira(plan_id: str, body: JiraExportIn, user: dict = Depends(ctx.require_maintainer)):
        return await _export(plan_id, body, user, "migration.export_jira", {"project": body.project_key},
                             lambda p, items: integrations.create_jira_issues(body.project_key, body.issue_type, p, items, body.labels))

    @router.post("/plans/{plan_id}/export/azure-boards")
    async def export_boards(plan_id: str, body: BoardsExportIn, user: dict = Depends(ctx.require_maintainer)):
        return await _export(plan_id, body, user, "migration.export_azure_boards", {"organization": body.organization, "project": body.project},
                             lambda p, items: integrations.create_boards_items(body.organization, body.project, body.work_item_type, p, items, body.tags,
                                                                               body.area_path, body.iteration_path))

    @router.get("/integrations")
    async def integrations_status():
        """Which trackers and code hosts have their settings in backend/.env (names only, never values)."""
        await enabled()
        env = os.environ.get
        return {"github": bool(env("GITHUB_TOKEN")), "azure_devops": bool(env("AZURE_DEVOPS_TOKEN")), "bitbucket": bool(env("BITBUCKET_TOKEN") or (env("BITBUCKET_USERNAME") and env("BITBUCKET_APP_PASSWORD"))),
                "bitbucket_server": bool(env("BITBUCKET_TOKEN") and env("BITBUCKET_SERVER_URL")),
                "jira": bool(env("JIRA_URL") and ((env("JIRA_EMAIL") and env("JIRA_API_TOKEN")) or env("JIRA_TOKEN")))}

    @router.get("/plans/{plan_id}/plan.pdf")
    async def plan_pdf(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        if not p.get("waves"):
            raise HTTPException(409, "Generate the plan first.")
        from report import build_plan_pdf   # report.py has no server imports
        items = await ctx.get_db().migration_items.find({"plan_id": p["_id"]}).sort([("wave", 1), ("kind", 1)]).to_list(5000)
        meta = await ctx.get_db().code_meta.find_one({"codebase": p["codebase"]}, {"migration.summary": 1})
        pdf = build_plan_pdf(plan_out(p), items, ((meta or {}).get("migration") or {}).get("summary"))
        name = "".join(c if c.isalnum() else "-" for c in p["codebase"]).strip("-") or "plan"
        return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}-migration-plan.pdf"'})

    # ---------------------------------------------------------------- work items

    @router.get("/plans/{plan_id}/items")
    async def list_items(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        return [item_out(i) async for i in ctx.get_db().migration_items.find({"plan_id": p["_id"]}).sort([("wave", 1), ("created_at", 1)])]

    @router.post("/plans/{plan_id}/items")
    async def create_item(plan_id: str, body: ItemIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        stamp = ctx.now()
        doc = {"plan_id": p["_id"], **body.model_dump(), "status": "todo", "actual_days": None, "pr_url": None, "issue_url": None, "source": "manual", "recipe": None, "detail": {},
               "created_at": stamp, "created_by": user["name"], "updated_at": stamp, "updated_by": user["name"]}
        res = await ctx.get_db().migration_items.insert_one(doc)
        await ctx.audit(user, "migration.item_create", body.title, {"plan": p["name"], "kind": body.kind})
        return item_out({**doc, "_id": res.inserted_id})

    @router.patch("/items/{item_id}")
    async def update_item(item_id: str, body: ItemUpdate, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        db = ctx.get_db()
        item = await db.migration_items.find_one({"_id": oid(item_id, "work item")})
        if not item:
            raise HTTPException(404, "That work item does not exist.")
        changes = {k: v for k, v in body.model_dump().items() if v is not None}
        if changes:
            await db.migration_items.update_one({"_id": item["_id"]}, {"$set": {**changes, "updated_at": ctx.now(), "updated_by": user["name"]}})
            await ctx.audit(user, "migration.item_update", item["title"], {k: {"from": item.get(k), "to": v} for k, v in changes.items() if item.get(k) != v})
        return item_out(await db.migration_items.find_one({"_id": item["_id"]}))

    # ---------------------------------------------------------------- runs (phase 2: prepare on .NET Framework)

    def run_out(r: dict, full: bool = False) -> dict:
        out = {k: v for k, v in r.items() if k not in ("_id", "plan_id", "diff", "log") or full}
        out.update({"id": str(r["_id"]), "plan_id": str(r["plan_id"]), "started_at": ctx.iso(r.get("started_at")), "finished_at": ctx.iso(r.get("finished_at"))})
        out.pop("_id", None)
        if full and r.get("status") in ("queued", "running"):
            out["log"] = "\n".join(runner.LIVE.get(str(r["_id"]), []))
        return out

    async def load_run(run_id: str) -> dict:
        r = await ctx.get_db().transformation_runs.find_one({"_id": oid(run_id, "run")})
        if not r:
            raise HTTPException(404, "That run does not exist.")
        return r

    def check_source(path: str) -> Path:
        roots = ctx.local_roots()
        if not roots:
            raise HTTPException(403, "Set LOCAL_IMPORT_ROOTS in backend/.env: runs only read solutions from those folders.")
        try:
            src = Path(path.strip().strip('"')).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            raise HTTPException(404, "That folder does not exist on the machine running DevAtlas.")
        if src.is_file():
            src = src.parent
        if not any(src == r or r in src.parents for r in roots):
            raise HTTPException(403, "That folder is outside LOCAL_IMPORT_ROOTS.")
        return src

    @router.get("/plans/{plan_id}/runs")
    async def list_runs(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        return [run_out(r) async for r in ctx.get_db().transformation_runs.find({"plan_id": p["_id"]}).sort("started_at", -1).limit(200)]

    @router.post("/plans/{plan_id}/runs")
    async def start_run(plan_id: str, body: RunIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        db = ctx.get_db()
        if not p.get("strategies"):
            raise HTTPException(409, "Generate the plan first.")
        if await db.transformation_runs.find_one({"plan_id": p["_id"], "status": {"$in": ["queued", "running"]}}):
            raise HTTPException(409, "A run is already in progress for this plan.")
        src = check_source(body.source_path)
        body.steps = [s for s in runner.STEPS if s in body.steps]   # always in pipeline order
        strategies = list((p.get("strategies") or {}).values())
        items = []
        if body.item_ids:
            items = await db.migration_items.find({"plan_id": p["_id"], "_id": {"$in": [oid(i, "work item") for i in body.item_ids]}}).to_list(500)
            paths = {i["project"] for i in items if i.get("project")}
        else:
            paths = {s["path"] for s in strategies if s["strategy"] != "done" and s.get("wave") is not None}
        meta = await db.code_meta.find_one({"codebase": p["codebase"]}, {"migration.projects": 1})
        ready = {x["path"]: x for x in ((meta or {}).get("migration") or {}).get("projects", [])}
        projects = [{"path": s["path"], "kind": s["kind"], "library_ok": s["kind"] == "Class library" and not ready.get(s["path"], {}).get("categories")}
                    for s in strategies if s["path"] in paths and (s["path"].lower().endswith(("proj")) or s["kind"] == "Classic ASP site")]
        if not projects:
            raise HTTPException(400, "None of the chosen work items belong to a .NET project.")
        sln = next((f for f in sorted(os.listdir(src)) if f.lower().endswith((".sln", ".slnx"))), None)
        start = None
        if body.base_run_id:
            base_run = await db.transformation_runs.find_one({"_id": oid(body.base_run_id, "run"), "plan_id": p["_id"]})
            if not base_run or not base_run.get("commit") or base_run.get("status") == "discarded":
                raise HTTPException(400, "The base run has no branch to start from (it made no changes or was discarded).")
            start = base_run["branch"]
        converting = bool(runner.NET10_STEPS & set(body.steps))
        char_input = None
        if "characterize" in body.steps:   # 4.4: the old app's recorded answers become tests for the new app
            recs = await db.parity_recordings.find({"plan_id": p["_id"], "side": "old", "entry_id": {"$ne": None}, "method": {"$in": sorted(parity.SAFE_METHODS)}},
                                                   {"_id": 0, "plan_id": 0, "sql": 0, "sql_objects": 0}).sort("at", 1).to_list(5000)
            entries = await plan_entries(p)
            char_input = {"recordings": recs, "entries": entries, "parity_rules": (p.get("parity") or {}).get("rules"),
                          "count": sum(len(v) for v in characterize.cases(recs, {e["entry_id"]: e["label"] for e in entries}).values())}
        gw_input = None
        if "gateway" in body.steps:   # 4.5: one route per entry point, all on the old app to start with
            gw_input = {"entries": await plan_entries(p), "learned": await learned_paths(p), "plan_id": str(p["_id"]),
                        "devatlas_url": os.environ.get("DEVATLAS_PUBLIC_URL")}
        wave_of = {s["path"]: s.get("wave") for s in strategies}
        run_key = secrets.token_hex(4)
        plan_key = re.sub(r"[^a-z0-9-]+", "-", p["codebase"].lower()).strip("-") or "plan"
        branch = f"migration/{plan_key}/{run_key}"
        doc = {"plan_id": p["_id"], "status": "queued", "steps": body.steps, "rules": body.rules if "code_fixes" in body.steps else [], "source_path": str(src),
               "branch": branch, "projects": [x["path"] for x in projects], "item_ids": [str(i["_id"]) for i in items], "build_requested": body.build,
               "tests_requested": body.tests, "started_at": ctx.now(), "started_by": user["name"], "results": [], "build": None, "commit": None,
               "kind": "convert" if converting else "prepare", "base_branch": start}
        res = await db.transformation_runs.insert_one(doc)
        rid = str(res.inserted_id)
        runner.LIVE[rid] = []
        await db.migration_plans.update_one({"_id": p["_id"]}, {"$set": {"source_path": str(src)}})
        await ctx.audit(user, "migration.run_start", p["name"], {"run": rid, "steps": body.steps, "source": str(src), "branch": branch})
        try:
            from roslyn import analyzer_command
            analyzer = analyzer_command()
        except Exception:  # pragma: no cover - analyzer is optional
            analyzer = None

        ai_cfg = None
        if {"codebehind", "classic_asp"} & set(body.steps) and p.get("ai_enabled"):   # 5.3: only when an owner switched it on AND it is on in Admin settings
            s = await ctx.get_settings()
            if ai_ready(s):
                ai_cfg = {"provider": s.get("ai_provider") or "anthropic", "model": s.get("ai_model") or None, "ollama_url": s.get("ollama_url")}

        def job() -> dict:
            out: dict = {"status": "running"}
            state: dict = {"recorder_rules": p.get("recorder"), "characterize": char_input, "gateway": gw_input, "ai": ai_cfg}
            try:
                info = runner.prepare(rid, plan_key, src, branch, start)
                out["workspace"] = info
                wt = Path(info["worktree"])
                out["results"] = runner.apply_steps(rid, wt, info["prefix"], projects, body.steps, body.rules, analyzer, state)
                summary = "; ".join(f"{r['step']}: {len(r['changed'])} files" for r in out["results"])
                title = "convert to .NET 10" if converting else "prepare for .NET 10"
                out["commit"] = runner.commit(rid, wt, f"DevAtlas: {title} ({', '.join(body.steps)})\n\n{summary}\n\nPlan: {p['name']}")
                if converting:
                    out["net10"] = {k: state.get(k) for k in ("net10_projects", "net10_targets", "smoke", "todos", "leftovers", "rewrite_stats", "recorder", "characterization", "adapters", "razor_pages", "codebehind", "classic_asp", "corewcf", "rest_api", "grpc_api", "remoting", "reports", "state_map")} | {"gateway": state.get("gateway_out")}
                if "build_fix" in body.steps and state.get("build"):
                    out["build"] = state["build"]
                elif converting and body.build and state.get("net10_targets"):
                    builds = [runner.build(rid, wt, info["prefix"], t, body.tests) for t in state["net10_targets"]]
                    out["build"] = {"ok": all(b["ok"] for b in builds), "errors": [e for b in builds for e in b["errors"]][:60],
                                    "error_count": sum(b["error_count"] for b in builds), "seconds": round(sum(b["seconds"] for b in builds), 1),
                                    "targets": state["net10_targets"]}
                elif body.build:
                    targets = [sln] if sln else [x["path"] for x in projects]
                    builds = [runner.build(rid, wt, info["prefix"], t, body.tests) for t in targets]
                    out["build"] = {"ok": all(b["ok"] for b in builds), "errors": [e for b in builds for e in b["errors"]][:60],
                                    "error_count": sum(b["error_count"] for b in builds), "seconds": round(sum(b["seconds"] for b in builds), 1),
                                    "targets": targets, **({"tests": builds[0].get("tests")} if body.tests else {})}
                built_ok = (out.get("build") or {}).get("ok", True) if (body.build or "build_fix" in body.steps) else True
                out["status"] = "succeeded" if (out["commit"] or {}).get("commit") and built_ok else \
                    "no_changes" if not (out["commit"] or {}).get("commit") else "build_failed"
            except runner.RunError as e:
                out["status"], out["error"] = "failed", str(e)
                runner._log(rid, f"!! {e}")
            except Exception as e:  # pragma: no cover - keep the run record honest
                out["status"], out["error"] = "failed", f"{type(e).__name__}: {e}"
                runner._log(rid, f"!! {out['error']}")
            return out

        async def background():
            await db.transformation_runs.update_one({"_id": res.inserted_id}, {"$set": {"status": "running"}})
            out = await asyncio.to_thread(job)
            commit = out.pop("commit", None) or {}
            log = "\n".join(runner.LIVE.pop(rid, []))
            await db.transformation_runs.update_one({"_id": res.inserted_id}, {"$set": {
                **out, "commit": commit.get("commit"), "stat": commit.get("stat"), "files_changed": commit.get("files", 0), "diff": commit.get("diff"),
                "diff_truncated": commit.get("diff_truncated", False), "log": log[-runner.MAX_LOG:], "finished_at": ctx.now()}})
            if out.get("status") in ("succeeded", "build_failed") and items:
                await db.migration_items.update_many({"_id": {"$in": [i["_id"] for i in items]}, "status": "todo"}, {"$set": {"status": "in_progress", "updated_at": ctx.now()}})
            leftovers = (out.get("net10") or {}).get("leftovers")
            if leftovers is not None:
                await build_items(p, rid, branch, leftovers, wave_of, user)

        task = asyncio.create_task(background())
        RUN_TASKS.add(task)
        task.add_done_callback(RUN_TASKS.discard)
        return run_out({**doc, "_id": res.inserted_id})

    async def build_items(p: dict, rid: str, branch: str, leftovers: list[dict], wave_of: dict, user: dict) -> None:
        """3.9: build errors the rules could not fix become work items (one per file); earlier ones still to do are replaced."""
        db = ctx.get_db()
        await db.migration_items.delete_many({"plan_id": p["_id"], "source": "build", "status": "todo"})
        stamp = ctx.now()
        docs = []
        for g in leftovers:
            rel = g["file"].split("/", 1)[1] if g["file"].startswith("src.net10/") else g["file"]
            project = next((path for path in wave_of if rel.startswith(path.rsplit("/", 1)[0] + "/")), None)
            codes = sorted({e["code"] for e in g["errors"]})
            docs.append({"plan_id": p["_id"], "title": f"Fix .NET 10 build: {rel} ({g.get('count', len(g['errors']))} errors)", "kind": "build_fix", "project": project,
                         "entry_id": None, "wave": wave_of.get(project) or 1, "strategy": "in_place", "estimate_days": min(3.0, 0.25 * g.get("count", 1)),
                         "status": "todo", "owner": None, "notes": None, "actual_days": None, "pr_url": None, "issue_url": None, "source": "build", "recipe": None,
                         "detail": {"file": g["file"], "errors": g["errors"], "codes": codes, "run_id": rid, "branch": branch},
                         "created_at": stamp, "created_by": user["name"], "updated_at": stamp, "updated_by": user["name"]})
        if docs:
            await db.migration_items.insert_many(docs)

    @router.get("/runs/{run_id}")
    async def get_run(run_id: str):
        await enabled()
        return run_out(await load_run(run_id), full=True)

    @router.get("/runs/{run_id}/patch")
    async def run_patch(run_id: str):
        await enabled()
        r = await load_run(run_id)
        if not r.get("commit") or not r.get("workspace") or not Path(r["workspace"]["worktree"]).exists():
            raise HTTPException(404, "This run has no changes to download (or its branch was discarded).")
        text = await asyncio.to_thread(runner.patch, r["workspace"])
        return Response(text, media_type="text/x-patch; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{r["branch"].replace("/", "-")}.patch"'})

    @router.post("/runs/{run_id}/discard")
    async def discard_run(run_id: str, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        r = await load_run(run_id)
        if r["status"] in ("queued", "running"):
            raise HTTPException(409, "Wait for the run to finish before discarding it.")
        lines = await asyncio.to_thread(runner.discard, r["workspace"], r["branch"]) if r.get("workspace") else []
        await ctx.get_db().transformation_runs.update_one({"_id": r["_id"]}, {"$set": {"status": "discarded", "discarded_at": ctx.now(), "discard_log": lines}})
        await ctx.audit(user, "migration.run_discard", r["branch"], {"run": run_id})
        return run_out(await load_run(run_id))

    @router.post("/runs/{run_id}/pull-request")
    async def open_pull_request(run_id: str, body: PullRequestIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        r = await load_run(run_id)
        if r.get("pr_url"):
            return run_out(r)
        if r["status"] != "succeeded" or not r.get("commit"):
            raise HTTPException(409, "Only a run that succeeded (changes committed and built) can become a pull request.")
        info = r.get("workspace") or {}
        if info.get("mode") != "worktree":
            raise HTTPException(409, "This solution is not in git, so there is nothing to push. Download the patch instead.")
        remote = integrations.parse_remote(await asyncio.to_thread(runner.remote_url, info["repo"]))
        if not remote:
            raise HTTPException(409, "The repository's origin is not on GitHub, Azure DevOps or Bitbucket. Push the branch yourself, or download the patch.")
        try:
            integrations.pr_request(remote, r["branch"], "main", "", "")     # checks the token before anything is pushed
        except ExportError as e:
            raise HTTPException(e.status, e.detail)
        p = await ctx.get_db().migration_plans.find_one({"_id": r["plan_id"]})
        try:
            await asyncio.to_thread(runner._git, run_id, ["push", "-u", "origin", r["branch"]], Path(info["worktree"]))
        except runner.RunError as e:
            raise HTTPException(502, f"git push failed: {e}")
        base = await asyncio.to_thread(runner.default_branch, info["repo"])
        notes = "\n".join(f"- **{x['step']}**: {len(x['changed'])} files. " + " ".join(x["notes"][:5]) for x in r.get("results", []))
        build = r.get("build") or {}
        pr_body = (f"Prepared by DevAtlas Migration Assistant for **{p['name']}** (target {p['target_framework']}). Behaviour should be unchanged on .NET Framework.\n\n"
                   f"{notes}\n\nBuild: {'passed' if build.get('ok') else 'not run' if not build else 'failed'}.\n\nReview the diff before merging.")
        try:
            url = await open_pr(remote, r["branch"], base, body.title or f"Prepare for .NET 10: {', '.join(r['steps'])}", pr_body)
        except ExportError as e:
            raise HTTPException(e.status, e.detail)
        await ctx.get_db().transformation_runs.update_one({"_id": r["_id"]}, {"$set": {"pr_url": url}})
        if r.get("item_ids"):
            await ctx.get_db().migration_items.update_many({"_id": {"$in": [ObjectId(i) for i in r["item_ids"]]}},
                                                           {"$set": {"status": "in_review", "pr_url": url, "updated_at": ctx.now(), "updated_by": user["name"]}})
        await ctx.audit(user, "migration.pull_request", r["branch"], {"run": run_id, "url": url, "host": remote["host"]})
        return run_out(await load_run(run_id))

    # ---------------------------------------------------------------- 4.1 request recorder: mask rules, import, entry points

    @router.get("/plans/{plan_id}/recorder")
    async def get_recorder(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        return {"rules": recorder.clean_rules(p.get("recorder")), "defaults": recorder.DEFAULT_RULES}

    @router.put("/plans/{plan_id}/recorder")
    async def set_recorder(plan_id: str, body: RecorderRules, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        rules = recorder.clean_rules(body.model_dump())
        for pat in rules["mask_patterns"]:
            try:
                re.compile(pat)
            except re.error as e:
                raise HTTPException(400, f"Pattern {pat!r} is not a valid regular expression: {e}.")
        await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {"recorder": rules, "updated_at": ctx.now(), "updated_by": user["name"]}})
        await ctx.audit(user, "migration.recorder_rules", p["name"], {k: len(v) for k, v in rules.items()})
        return {"rules": rules, "defaults": recorder.DEFAULT_RULES}

    async def plan_entries(p: dict) -> list[dict]:
        return [{"entry_id": i["entry_id"], "label": i["title"].split(" (")[0], "route": (i.get("detail") or {}).get("route") or "",
                 "verbs": (i.get("detail") or {}).get("verbs") or [], "expected": recorder.expected_objects((i.get("detail") or {}).get("touches")),
                 "wave": i.get("wave"), "project": i.get("project")}
                async for i in ctx.get_db().migration_items.find({"plan_id": p["_id"], "kind": "entry_point", "entry_id": {"$ne": None}},
                                                                 {"entry_id": 1, "title": 1, "detail.route": 1, "detail.verbs": 1, "detail.touches": 1, "wave": 1, "project": 1})]

    async def link_sql(p: dict) -> int:
        """4.2: attach old-app SQL events (Extended Events export) to the old-app recordings that were running at the time."""
        db = ctx.get_db()
        events = await db.parity_sql.find({"plan_id": p["_id"], "recording_id": None}).sort("t", 1).to_list(20000)
        if not events:
            return 0
        times = [e["t"] for e in events if e.get("t") is not None]
        if not times:
            return 0
        recs = await db.parity_recordings.find({"plan_id": p["_id"], "side": "old"}, {"at": 1, "duration_ms": 1}).to_list(20000)
        hits = recorder.assign_sql(recs, events)
        by_rec: dict = {}
        for j, i in hits.items():
            by_rec.setdefault(i, []).append(events[j])
        for i, evs in by_rec.items():
            r = recs[i]
            sql = [{"text": e["text"], "type": e["type"], "params": [], "ms": round(e["duration_us"] / 1000, 2) if e.get("duration_us") is not None else None,
                    "objects": e["objects"]} for e in evs]
            await db.parity_recordings.update_one({"_id": r["_id"]}, {"$push": {"sql": {"$each": sql}},
                                                                       "$addToSet": {"sql_objects": {"$each": sorted({o for e in evs for o in e["objects"]})}}})
            await db.parity_sql.update_many({"_id": {"$in": [e["_id"] for e in evs]}}, {"$set": {"recording_id": r["_id"]}})
        return len(hits)

    async def learned_paths(p: dict) -> dict:
        """(method, path) -> entry id, from new-app recordings matched by their route values: lets old-app recordings of '/'
        (served by a default route) find their entry point."""
        out: dict = {}
        async for r in ctx.get_db().parity_recordings.find({"plan_id": p["_id"], "side": "new", "matched_by": "route_values"}, {"method": 1, "path": 1, "entry_id": 1}):
            out.setdefault((r["method"].upper(), r["path"].rstrip("/").lower() or "/"), r["entry_id"])
        return out

    @router.post("/plans/{plan_id}/recordings")
    async def import_recordings(plan_id: str, body: RecordingsIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        db = ctx.get_db()
        sql_lines: list = []
        recs, problems = recorder.parse_lines(body.content, sql_lines)
        if not recs and not sql_lines:
            raise HTTPException(400, "No DevAtlas recordings in that file. " + "; ".join(problems[:3]))
        masker = recorder.Masker(p.get("recorder"))
        entries = await plan_entries(p)
        labels = {e["entry_id"]: e["label"] for e in entries}
        match = recorder.build_matcher(entries)
        stamp = ctx.now()
        batch = secrets.token_hex(6)
        cleaned = [recorder.clean_record(r, masker) for r in recs]
        # new-app lines first, so the paths they teach are known when old-app lines are matched
        cleaned.sort(key=lambda r: 0 if r["side"] == "new" else 1)
        learned = await learned_paths(p)
        imported = duplicates = 0
        for r in cleaned:
            if r["rid"] and await db.parity_recordings.find_one({"plan_id": p["_id"], "rid": r["rid"]}, {"_id": 1}):
                duplicates += 1
                continue
            entry_id, how = match(r, learned)
            if how == "route_values":
                learned.setdefault((r["method"], r["path"].rstrip("/").lower() or "/"), entry_id)
            await db.parity_recordings.insert_one({**r, "plan_id": p["_id"], "entry_id": entry_id, "entry_label": labels.get(entry_id), "matched_by": how,
                                                   "batch": batch, "file_name": body.file_name, "imported_at": stamp, "imported_by": user["name"]})
            imported += 1
        # recordings imported earlier without an entry point may match now
        rematched = 0
        async for r in db.parity_recordings.find({"plan_id": p["_id"], "entry_id": None}, {"method": 1, "path": 1, "route": 1, "side": 1}):
            entry_id, how = match(r, learned)
            if entry_id:
                await db.parity_recordings.update_one({"_id": r["_id"]}, {"$set": {"entry_id": entry_id, "entry_label": labels.get(entry_id), "matched_by": how}})
                rematched += 1
        sql_new = 0
        for s in sql_lines:
            e = recorder.clean_sql_event(s, masker)
            key = {"plan_id": p["_id"], "at": e["at"], "text": e["text"], "duration_us": e["duration_us"]}
            if await db.parity_sql.find_one(key, {"_id": 1}):
                duplicates += 1
                continue
            await db.parity_sql.insert_one({**e, "plan_id": p["_id"], "side": s["side"], "recording_id": None, "batch": batch, "imported_at": stamp})
            sql_new += 1
        linked = await link_sql(p)
        sides = {s: sum(1 for r in cleaned if r["side"] == s) for s in recorder.SIDES}
        await ctx.audit(user, "migration.recordings_import", p["name"], {"imported": imported, "duplicates": duplicates, "file": body.file_name, "sql": sql_new, **sides})
        return {"imported": imported, "duplicates": duplicates, "skipped": len(problems), "problems": problems[:20], "rematched": rematched,
                "sides": sides, "sql_events": sql_new, "sql_linked": linked, "summary": await recording_summary(p)}

    async def recording_summary(p: dict) -> dict:
        db = ctx.get_db()
        entries = await plan_entries(p)
        rows: dict = {e["entry_id"]: {"entry_id": e["entry_id"], "label": e["label"], "route": e["route"], "old": 0, "new": 0, "statuses": {"old": {}, "new": {}},
                                      "last_at": None} for e in entries}
        pipeline = [{"$match": {"plan_id": p["_id"]}},
                    {"$group": {"_id": {"e": "$entry_id", "s": "$side", "st": "$status"}, "n": {"$sum": 1}, "last": {"$max": "$at"}}}]
        unmatched = {"old": 0, "new": 0}
        total = 0
        async for g in db.parity_recordings.aggregate(pipeline):
            e, s, st, n = g["_id"].get("e"), g["_id"]["s"], g["_id"].get("st"), g["n"]
            total += n
            if e is None or e not in rows:
                unmatched[s] = unmatched.get(s, 0) + n
                continue
            row = rows[e]
            row[s] += n
            row["statuses"][s][str(st)] = row["statuses"][s].get(str(st), 0) + n
            row["last_at"] = max(filter(None, [row["last_at"], g.get("last")]), default=None)
        seen: dict = {}
        async for g in db.parity_recordings.aggregate([{"$match": {"plan_id": p["_id"], "entry_id": {"$ne": None}}}, {"$unwind": "$sql_objects"},
                                                       {"$group": {"_id": {"e": "$entry_id", "s": "$side"}, "objects": {"$addToSet": "$sql_objects"}}}]):
            seen[(g["_id"]["e"], g["_id"]["s"])] = set(g["objects"])
        expected = {e["entry_id"]: set(e["expected"]) for e in entries}
        for e, row in rows.items():
            old, new, exp = seen.get((e, "old"), set()), seen.get((e, "new"), set()), expected.get(e, set())
            row["sql"] = {"expected": sorted(exp), "old": sorted(old), "new": sorted(new), "only_old": sorted(old - new) if row["new"] else [],
                          "only_new": sorted(new - old) if row["old"] else [], "unexpected": sorted((old | new) - exp) if exp else [],
                          "not_seen": sorted(exp - (old | new)) if (old or new) else []}
        unlinked = await db.parity_sql.count_documents({"plan_id": p["_id"], "recording_id": None})
        out = sorted(rows.values(), key=lambda r: (-(r["old"] + r["new"]), r["label"]))
        covered = sum(1 for r in out if r["old"] and r["new"])
        return {"total": total, "entries": out, "unmatched": unmatched, "entry_points": len(out), "covered_both": covered, "sql_unlinked": unlinked,
                "sql_events": await db.parity_sql.count_documents({"plan_id": p["_id"]}),
                "recorded_any": sum(1 for r in out if r["old"] or r["new"])}

    @router.get("/plans/{plan_id}/recordings/summary")
    async def get_recording_summary(plan_id: str):
        await enabled()
        return await recording_summary(await load_plan(plan_id))

    def recording_out(r: dict, full: bool) -> dict:
        out = {k: v for k, v in r.items() if k not in ("_id", "plan_id", "request", "response")}
        out.update({"id": str(r["_id"]), "imported_at": ctx.iso(r.get("imported_at"))})
        if full:
            out["request"], out["response"] = r.get("request"), r.get("response")
        else:
            out["response_size"] = (r.get("response") or {}).get("size")
            out["response_type"] = (r.get("response") or {}).get("content_type")
        return out

    @router.get("/plans/{plan_id}/recordings")
    async def list_recordings(plan_id: str, entry_id: str | None = None, side: str | None = None, unmatched: bool = False, limit: int = 100):
        await enabled()
        p = await load_plan(plan_id)
        q: dict = {"plan_id": p["_id"]}
        if unmatched:
            q["entry_id"] = None
        elif entry_id:
            q["entry_id"] = entry_id
        if side in recorder.SIDES:
            q["side"] = side
        cur = ctx.get_db().parity_recordings.find(q, {"request.body": 0, "response.body": 0}).sort("at", -1).limit(max(1, min(limit, 500)))
        return [recording_out(r, False) async for r in cur]

    @router.get("/recordings/{recording_id}")
    async def get_recording(recording_id: str):
        await enabled()
        r = await ctx.get_db().parity_recordings.find_one({"_id": oid(recording_id, "recording")})
        if not r:
            raise HTTPException(404, "That recording does not exist.")
        return recording_out(r, True)

    @router.delete("/plans/{plan_id}/recordings")
    async def clear_recordings(plan_id: str, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        n = (await ctx.get_db().parity_recordings.delete_many({"plan_id": p["_id"]})).deleted_count
        await ctx.get_db().parity_sql.delete_many({"plan_id": p["_id"]})
        await ctx.audit(user, "migration.recordings_clear", p["name"], {"removed": n})
        return {"removed": n}

    # ---------------------------------------------------------------- 4.3 replay and compare

    def parity_settings_out(p: dict) -> dict:
        s = p.get("parity") or {}
        return {"old_url": s.get("old_url"), "new_url": s.get("new_url"), "rules": parity.clean_rules(s.get("rules")), "defaults": parity.DEFAULT_RULES,
                "allowed_hosts": sorted(parity.allowed_hosts()), "screenshots": screens.available()}

    @router.get("/plans/{plan_id}/parity/settings")
    async def get_parity_settings(plan_id: str):
        await enabled()
        return parity_settings_out(await load_plan(plan_id))

    @router.put("/plans/{plan_id}/parity/settings")
    async def set_parity_settings(plan_id: str, body: ParitySettingsIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        cur = p.get("parity") or {}
        new = {"old_url": (body.old_url or "").strip() or None, "new_url": (body.new_url or "").strip() or None,
               "rules": parity.clean_rules(body.rules.model_dump(exclude_none=True) if body.rules else cur.get("rules"))}
        for which in ("old_url", "new_url"):
            err = parity.check_target(new[which])
            if err:
                raise HTTPException(400, f"{'Old' if which == 'old_url' else 'New'} app URL: {err}")
        for pat in new["rules"]["body_patterns"]:
            try:
                re.compile(pat)
            except re.error as e:
                raise HTTPException(400, f"Pattern {pat!r} is not a valid regular expression: {e}.")
        await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {"parity": new, "updated_at": ctx.now(), "updated_by": user["name"]}})
        await ctx.audit(user, "migration.parity_settings", p["name"], {"old_url": new["old_url"], "new_url": new["new_url"]})
        return parity_settings_out(await load_plan(plan_id))

    def replay_out(r: dict) -> dict:
        out = {k: v for k, v in r.items() if k not in ("_id", "plan_id")}
        out.update({"id": str(r["_id"]), "plan_id": str(r["plan_id"]), "started_at": ctx.iso(r.get("started_at")), "finished_at": ctx.iso(r.get("finished_at"))})
        if r.get("status") in ("queued", "running"):
            out["progress"] = REPLAY_PROGRESS.get(str(r["_id"]))
        return out

    @router.post("/plans/{plan_id}/parity/replays")
    async def start_replay(plan_id: str, body: ReplayIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        db = ctx.get_db()
        settings = p.get("parity") or {}
        new_url, old_url = settings.get("new_url"), settings.get("old_url")
        if not new_url:
            raise HTTPException(400, "Set the new app's URL first (Parity settings).")
        for u in (old_url, new_url):   # the allow-list may have changed since the URL was saved
            err = parity.check_target(u)
            if err:
                raise HTTPException(400, err)
        if await db.parity_replays.find_one({"plan_id": p["_id"], "status": {"$in": ["queued", "running"]}}):
            raise HTTPException(409, "A replay is already running for this plan.")
        if body.screenshots and not old_url:
            raise HTTPException(400, "Screenshots need the old app's URL (Parity settings): recorded responses cannot be drawn.")
        if body.screenshots and not screens.available():
            raise HTTPException(400, "No browser for screenshots on the server: install Playwright, Edge or Chrome, or set PARITY_BROWSER.")
        q: dict = {"plan_id": p["_id"], "side": "old", "entry_id": {"$in": body.entry_ids} if body.entry_ids else {"$ne": None}}
        if not body.include_unsafe:
            q["method"] = {"$in": sorted(parity.SAFE_METHODS)}
        recs, seen = [], set()
        async for r in db.parity_recordings.find(q).sort("at", 1):
            k = parity.request_key(r)
            if k not in seen:
                seen.add(k)
                recs.append(r)
            if len(recs) >= body.limit:
                break
        if not recs:
            raise HTTPException(400, "No old-app recordings to replay" + ("" if body.include_unsafe else " (only GET, HEAD and OPTIONS are replayed unless you allow others)") + ".")
        summary = await recording_summary(p)
        sql_of = {e["entry_id"]: {"old": e["sql"]["old"], "new": e["sql"]["new"]} for e in summary["entries"] if e.get("sql") and e["old"] and e["new"]}
        entries = {e["entry_id"]: e for e in await plan_entries(p)}
        rules = parity.clean_rules(settings.get("rules"))
        doc = {"plan_id": p["_id"], "status": "queued", "old_url": old_url, "new_url": new_url, "mode": "live" if old_url else "recorded",
               "include_unsafe": body.include_unsafe, "screenshots": body.screenshots, "requests": len(recs), "rules": rules, "started_at": ctx.now(), "started_by": user["name"]}
        rid = str((await db.parity_replays.insert_one(doc)).inserted_id)
        REPLAY_PROGRESS[rid] = {"done": 0, "total": len(recs)}
        await ctx.audit(user, "migration.parity_replay", p["name"], {"replay": rid, "requests": len(recs), "old": old_url, "new": new_url, "unsafe": body.include_unsafe})
        masker = recorder.Masker(p.get("recorder"))
        norm = parity.Normaliser(rules)

        def visual(r: dict, old: dict, new: dict, shots: list[int]) -> dict | None:
            """5.6: screenshots of a GET page that answered 200 with HTML on both sides (at most SCREENS_MAX per replay)."""
            html = all(s.get("status") == 200 and "html" in (s.get("content_type") or "").lower() for s in (old, new))
            if not (body.screenshots and r["method"] == "GET" and html) or shots[0] >= SCREENS_MAX:
                return None
            shots[0] += 1
            path = r["path"] + (r.get("query") or "")
            a, err_a = screens.capture(old_url.rstrip("/") + path)
            b, err_b = screens.capture(new_url.rstrip("/") + path)
            if err_a or err_b:
                return {"error": "; ".join(f"{side} app: {e}" for side, e in (("old", err_a), ("new", err_b)) if e)}
            return screens.compare(a, b)

        def job() -> list[dict]:
            out = []
            shots = [0]
            with httpx.Client(timeout=30, follow_redirects=False, verify=False) as client:   # test environments, often with development certificates
                for r in recs:
                    if old_url:
                        old = parity.send(client, old_url, r)
                    else:
                        resp = r.get("response") or {}
                        old = {"status": r.get("status"), "headers": resp.get("headers"), "content_type": resp.get("content_type"),
                               "body": resp.get("body"), "truncated": resp.get("truncated"), "size": resp.get("size"), "recorded": True}
                    new = parity.send(client, new_url, r)
                    if not old_url and new.get("body"):
                        new["body"] = masker.body(new["body"], new.get("content_type"))   # the recorded body was masked: mask the new one the same way
                    res = parity.compare(old, new, norm, sql_of.get(r["entry_id"]))
                    vis = visual(r, old, new, shots)
                    if vis is not None:
                        parity.add_visual(res, vis, rules["visual_tolerance"])
                        res["visual"] = {k: vis.get(k) for k in ("changed_pct", "box", "size", "error")}
                        res["_screens"] = {k: vis[k] for k in ("old", "new", "diff") if vis.get(k)}
                    for side in (old, new):
                        if side.get("body"):
                            side["body"] = masker.body(side["body"], side.get("content_type"))
                    out.append({"route": r["entry_id"], "recording_id": r["_id"],
                                "request": {"method": r["method"], "path": r["path"], "query": r.get("query")},
                                "old": parity.excerpt(old), "new": parity.excerpt(new), **res})
                    REPLAY_PROGRESS[rid]["done"] += 1
            return out

        async def background():
            await db.parity_replays.update_one({"_id": ObjectId(rid)}, {"$set": {"status": "running"}})
            try:
                results = await asyncio.to_thread(job)
                stamp = ctx.now()
                if results:
                    pics = [x.pop("_screens", None) for x in results]
                    ins = await db.parity_results.insert_many([{**x, "plan_id": p["_id"], "replay_id": ObjectId(rid), "at": stamp,
                                                                "entry_label": (entries.get(x["route"]) or {}).get("label")} for x in results])
                    docs = [{"plan_id": p["_id"], "replay_id": ObjectId(rid), "result_id": i, "images": {k: Binary(v) for k, v in pic.items()}}
                            for i, pic in zip(ins.inserted_ids, pics) if pic]
                    if docs:
                        await db.parity_screens.insert_many(docs)
                routes: dict = {}
                for x in results:
                    g = routes.setdefault(x["route"], {"entry_id": x["route"], "label": (entries.get(x["route"]) or {}).get("label"),
                                                       "route": (entries.get(x["route"]) or {}).get("route"), "wave": (entries.get(x["route"]) or {}).get("wave"),
                                                       "total": 0, "equal": 0, "failed_checks": {}})
                    g["total"] += 1
                    g["equal"] += 1 if x["equal"] else 0
                    for k, v in x["checks"].items():
                        if v is False:
                            g["failed_checks"][k] = g["failed_checks"].get(k, 0) + 1
                for g in routes.values():
                    g["score"] = round(100 * g["equal"] / g["total"], 1)
                    g["green"] = g["score"] >= rules["threshold"]
                rows = sorted(routes.values(), key=lambda g: (g["score"], g["label"] or ""))
                total = len(results)
                await db.parity_replays.update_one({"_id": ObjectId(rid)}, {"$set": {
                    "status": "succeeded", "finished_at": ctx.now(), "routes": rows, "equal": sum(1 for x in results if x["equal"]), "total": total,
                    "score": round(100 * sum(1 for x in results if x["equal"]) / total, 1) if total else None,
                    "green_routes": sum(1 for g in rows if g["green"])}})
            except Exception as e:  # noqa: BLE001
                await db.parity_replays.update_one({"_id": ObjectId(rid)}, {"$set": {"status": "failed", "error": f"{type(e).__name__}: {e}"[:500], "finished_at": ctx.now()}})
            finally:
                REPLAY_PROGRESS.pop(rid, None)

        task = asyncio.create_task(background())
        RUN_TASKS.add(task)
        task.add_done_callback(RUN_TASKS.discard)
        return replay_out(await db.parity_replays.find_one({"_id": ObjectId(rid)}))

    @router.get("/plans/{plan_id}/parity/replays")
    async def list_replays(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        return [replay_out(r) async for r in ctx.get_db().parity_replays.find({"plan_id": p["_id"]}, {"routes": 0}).sort("started_at", -1).limit(50)]

    @router.get("/parity/replays/{replay_id}")
    async def get_replay(replay_id: str):
        await enabled()
        r = await ctx.get_db().parity_replays.find_one({"_id": oid(replay_id, "replay")})
        if not r:
            raise HTTPException(404, "That replay does not exist.")
        return replay_out(r)

    def result_out(r: dict, full: bool) -> dict:
        out = {k: v for k, v in r.items() if k not in ("_id", "plan_id", "replay_id", "recording_id")}
        out.update({"id": str(r["_id"]), "replay_id": str(r["replay_id"]) if r.get("replay_id") else None,
                    "recording_id": str(r["recording_id"]) if r.get("recording_id") else None, "at": ctx.iso(r.get("at"))})
        if not full:
            for side in ("old", "new"):
                if isinstance(out.get(side), dict):
                    out[side] = {k: v for k, v in out[side].items() if k != "body"}
        return out

    @router.get("/plans/{plan_id}/parity")
    async def list_parity(plan_id: str, replay_id: str | None = None, route: str | None = None, failed: bool = False, limit: int = 200):
        await enabled()
        p = await load_plan(plan_id)
        q: dict = {"plan_id": p["_id"]}
        if replay_id:
            q["replay_id"] = oid(replay_id, "replay")
        if route:
            q["route"] = route
        if failed:
            q["equal"] = False
        cur = ctx.get_db().parity_results.find(q, {"old.body": 0, "new.body": 0}).sort("at", -1).limit(max(1, min(limit, 1000)))
        return [result_out(r, False) async for r in cur]

    @router.get("/parity/results/{result_id}")
    async def get_parity_result(result_id: str):
        await enabled()
        r = await ctx.get_db().parity_results.find_one({"_id": oid(result_id, "parity result")})
        if not r:
            raise HTTPException(404, "That result does not exist.")
        out = result_out(r, True)
        shot = await ctx.get_db().parity_screens.find_one({"result_id": r["_id"]})
        if shot:   # 5.6: the screenshots, as data URLs (the API needs a token, so an <img src> to an endpoint would not load)
            out["screens"] = {k: "data:image/jpeg;base64," + base64.b64encode(bytes(v)).decode("ascii") for k, v in (shot.get("images") or {}).items()}
        return out

    # ------------------------------------------------------------------ 4.5 the strangler-fig gateway

    async def latest_parity(p: dict) -> dict:
        reps = await ctx.get_db().parity_replays.find({"plan_id": p["_id"], "status": "succeeded"}).sort("started_at", -1).limit(6).to_list(6)
        r = reps[0] if reps else None
        history: dict = {}
        for rep in reversed(reps):   # oldest first: the trend of each route over the last replays (4.7)
            for g in rep.get("routes") or []:
                history.setdefault(g["entry_id"], []).append(g["score"])
        return {"replay": r, "routes": {g["entry_id"]: g for g in (r or {}).get("routes") or []}, "history": history}

    def request_out(r: dict) -> dict:
        return {"id": str(r["_id"]), "entry_id": r["entry_id"], "label": r.get("label"), "target": r["target"], "status": r["status"], "note": r.get("note"),
                "parity": r.get("parity"), "requested_by": (r.get("requested_by") or {}).get("name"), "requested_by_id": (r.get("requested_by") or {}).get("id"),
                "requested_at": ctx.iso(r.get("requested_at")), "decided_by": (r.get("decided_by") or {}).get("name"), "decided_at": ctx.iso(r.get("decided_at")),
                "decision_note": r.get("decision_note")}

    def gw_targets(g: dict) -> dict:
        """Route states are stored under a hash of the entry id (entry ids contain dots, which MongoDB reads as nesting)."""
        return {v["entry_id"]: v for v in (g.get("routes") or {}).values() if isinstance(v, dict) and v.get("entry_id")}

    async def gateway_view(p: dict) -> dict:
        g = p.get("gateway") or {}
        entries = await plan_entries(p)
        targets = gw_targets(g)
        table = gateway.route_table(entries, targets, await learned_paths(p), g.get("version", 0), g.get("force_old", False))
        routable = {r["id"]: r for r in table["routes"]}
        par = await latest_parity(p)
        pending = {r["entry_id"]: request_out(r) async for r in ctx.get_db().gateway_requests.find({"plan_id": p["_id"], "status": "pending"})}
        recent = [request_out(r) async for r in ctx.get_db().gateway_requests.find({"plan_id": p["_id"], "status": {"$ne": "pending"}}).sort("decided_at", -1).limit(10)]
        rows = []
        for e in sorted(entries, key=lambda x: (x.get("wave") or 0, x["label"])):
            st = targets.get(e["entry_id"]) or {}
            pr = par["routes"].get(e["entry_id"])
            rows.append({"entry_id": e["entry_id"], "label": e["label"], "route": e["route"], "wave": e["wave"], "project": e["project"],
                         "paths": (routable.get(e["entry_id"]) or {}).get("paths") or [], "target": st.get("target", "old"),
                         "switched_at": ctx.iso(st.get("at")), "switched_by": st.get("by"),
                         "parity": {"score": pr["score"], "green": pr["green"], "total": pr["total"]} if pr else None,
                         "history": par["history"].get(e["entry_id"], []), "request": pending.get(e["entry_id"])})
        rep = par["replay"]
        return {"version": g.get("version", 0), "force_old": g.get("force_old", False), "key_hint": g.get("key_hint"), "key_created_at": ctx.iso(g.get("key_at")),
                "last_poll": ctx.iso(g.get("last_poll")), "config_path": f"/api/migration/gateway-config/{p['_id']}", "key_header": gateway.KEY_HEADER,
                "replay": {"id": str(rep["_id"]), "at": ctx.iso(rep.get("started_at")), "score": rep.get("score"), "threshold": rep["rules"]["threshold"]} if rep else None,
                "on_new": sum(1 for r in rows if r["target"] == "new"), "routes": rows, "pending": list(pending.values()), "recent_decisions": recent}

    async def bump_gateway(p: dict, sets: dict) -> None:
        await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {**sets, "updated_at": ctx.now()}, "$inc": {"gateway.version": 1}})

    @router.get("/plans/{plan_id}/gateway")
    async def get_gateway(plan_id: str):
        await enabled()
        return await gateway_view(await load_plan(plan_id))

    @router.post("/plans/{plan_id}/gateway/key")
    async def gateway_key(plan_id: str, user: dict = Depends(ctx.require_maintainer)):
        """A new key for the gateway to read its route table. Shown once; the old key stops working."""
        await enabled()
        p = await load_plan(plan_id)
        key, hashed = gateway.new_key()
        await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {"gateway.key_hash": hashed, "gateway.key_hint": key[-4:], "gateway.key_at": ctx.now()}})
        await ctx.audit(user, "migration.gateway_key", p["name"], {"hint": key[-4:]})
        return {"key": key, "header": gateway.KEY_HEADER, "config_path": f"/api/migration/gateway-config/{p['_id']}"}

    def route_row(view: dict, entry_id: str) -> dict:
        row = next((r for r in view["routes"] if r["entry_id"] == entry_id), None)
        if not row:
            raise HTTPException(404, "That entry point is not in this plan.")
        return row

    def can_go_new(view: dict, row: dict) -> None:
        if view["force_old"]:
            raise HTTPException(409, "Everything is rolled back to the old app. Resume the gateway before switching routes.")
        if not row["paths"]:
            raise HTTPException(400, "The gateway has no path to match for this entry point yet. Record it on the new app so DevAtlas learns its path.")
        if not (row["parity"] or {}).get("green"):
            raise HTTPException(400, "Only green routes can move to the new app. Replay and compare until this route reaches the threshold.")

    async def apply_switch(p: dict, row: dict, target: str, user: dict, note: str | None, approved: dict | None = None) -> None:
        await bump_gateway(p, {f"gateway.routes.{gateway.route_key(row['entry_id'])}": {
            "entry_id": row["entry_id"], "target": target, "at": ctx.now(), "by": user["name"], "note": note,
            "requested_by": (approved or {}).get("requested_by", {}).get("name") if approved else None}})
        await ctx.audit(user, "migration.gateway_switch", p["name"], {"entry": row["label"], "to": target, "parity": (row["parity"] or {}).get("score"), "note": note,
                                                                      "requested_by": (approved or {}).get("requested_by", {}).get("name") if approved else None})

    @router.post("/plans/{plan_id}/gateway/switch")
    async def gateway_switch(plan_id: str, body: GatewaySwitchIn, user: dict = Depends(ctx.require_maintainer)):
        """Back to the old app needs one person. To the new app needs a request and an owner's approval (4.7)."""
        await enabled()
        p = await load_plan(plan_id)
        view = await gateway_view(p)
        row = route_row(view, body.entry_id)
        if body.target == row["target"]:
            return view
        if body.target == "new":
            raise HTTPException(403, "Moving a route to the new app needs two people: a maintainer requests it and an owner approves it.")
        await apply_switch(p, row, "old", user, body.note)
        await ctx.get_db().gateway_requests.update_many({"plan_id": p["_id"], "entry_id": row["entry_id"], "status": "pending"},
                                                        {"$set": {"status": "cancelled", "decided_by": {"id": user["id"], "name": user["name"]}, "decided_at": ctx.now(),
                                                                  "decision_note": "route switched back to the old app"}})
        return await gateway_view(await load_plan(plan_id))

    @router.post("/plans/{plan_id}/gateway/requests")
    async def gateway_request(plan_id: str, body: GatewayRequestIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        view = await gateway_view(p)
        row = route_row(view, body.entry_id)
        if row["target"] == "new":
            raise HTTPException(409, "This route already goes to the new app.")
        if row["request"]:
            raise HTTPException(409, "There is already a request for this route.")
        can_go_new(view, row)
        doc = {"plan_id": p["_id"], "entry_id": row["entry_id"], "label": row["label"], "target": "new", "status": "pending", "note": body.note,
               "parity": row["parity"], "requested_by": {"id": user["id"], "name": user["name"]}, "requested_at": ctx.now()}
        await ctx.get_db().gateway_requests.insert_one(doc)
        await ctx.audit(user, "migration.gateway_request", p["name"], {"entry": row["label"], "to": "new", "parity": (row["parity"] or {}).get("score"), "note": body.note})
        return await gateway_view(await load_plan(plan_id))

    async def load_request(request_id: str) -> tuple[dict, dict]:
        r = await ctx.get_db().gateway_requests.find_one({"_id": oid(request_id, "request")})
        if not r:
            raise HTTPException(404, "That request does not exist.")
        if r["status"] != "pending":
            raise HTTPException(409, f"That request is already {r['status']}.")
        p = await ctx.get_db().migration_plans.find_one({"_id": r["plan_id"]})
        if not p:
            raise HTTPException(404, "That plan does not exist.")
        return r, p

    async def decide(r: dict, user: dict, status: str, note: str | None) -> None:
        await ctx.get_db().gateway_requests.update_one({"_id": r["_id"], "status": "pending"}, {"$set": {
            "status": status, "decided_by": {"id": user["id"], "name": user["name"]}, "decided_at": ctx.now(), "decision_note": note}})

    @router.post("/gateway/requests/{request_id}/approve")
    async def gateway_approve(request_id: str, body: GatewayDecisionIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        r, p = await load_request(request_id)
        if user.get("role") != "owner":
            raise HTTPException(403, "Only an owner can approve moving a route to the new app.")
        if (r.get("requested_by") or {}).get("id") == user["id"]:
            raise HTTPException(403, "Someone other than the requester must approve it.")
        view = await gateway_view(p)
        row = route_row(view, r["entry_id"])
        can_go_new(view, row)   # parity may have changed since the request
        await decide(r, user, "approved", body.note)
        await apply_switch(p, row, "new", user, body.note or r.get("note"), approved=r)
        await ctx.audit(user, "migration.gateway_approve", p["name"], {"entry": row["label"], "requested_by": r["requested_by"]["name"],
                                                                       "parity": (row["parity"] or {}).get("score"), "note": body.note})
        return await gateway_view(await load_plan(str(p["_id"])))

    @router.post("/gateway/requests/{request_id}/reject")
    async def gateway_reject(request_id: str, body: GatewayDecisionIn, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        r, p = await load_request(request_id)
        mine = (r.get("requested_by") or {}).get("id") == user["id"]
        if user.get("role") != "owner" and not mine:
            raise HTTPException(403, "Only an owner or the requester can turn a request down.")
        await decide(r, user, "cancelled" if mine else "rejected", body.note)
        await ctx.audit(user, "migration.gateway_reject", p["name"], {"entry": r.get("label"), "requested_by": r["requested_by"]["name"], "withdrawn": mine, "note": body.note})
        return await gateway_view(await load_plan(str(p["_id"])))

    @router.post("/plans/{plan_id}/gateway/rollback")
    async def gateway_rollback(plan_id: str, user: dict = Depends(ctx.require_maintainer)):
        """One click: every route back to the old app (the gateway picks it up at its next poll)."""
        await enabled()
        p = await load_plan(plan_id)
        on_new = [k for k, v in gw_targets(p.get("gateway") or {}).items() if v.get("target") == "new"]
        stamp = ctx.now()
        await bump_gateway(p, {"gateway.force_old": True, **{f"gateway.routes.{gateway.route_key(k)}": {"entry_id": k, "target": "old", "at": stamp, "by": user["name"], "note": "rollback"}
                                                              for k in on_new}})
        await ctx.audit(user, "migration.gateway_rollback", p["name"], {"routes": len(on_new)})
        return await gateway_view(await load_plan(plan_id))

    @router.post("/plans/{plan_id}/gateway/resume")
    async def gateway_resume(plan_id: str, user: dict = Depends(ctx.require_maintainer)):
        """Lift a rollback: routes can be switched to the new app again (all of them start on the old app)."""
        await enabled()
        p = await load_plan(plan_id)
        await bump_gateway(p, {"gateway.force_old": False})
        await ctx.audit(user, "migration.gateway_resume", p["name"], {})
        return await gateway_view(await load_plan(plan_id))

    outer = APIRouter()
    outer.include_router(router)
    public = APIRouter(prefix="/api/migration")

    @public.get("/gateway-config/{plan_id}")
    async def gateway_config(plan_id: str, request: Request):
        """Read by the generated gateway with the plan's gateway key (no user session). Returns its route table."""
        try:
            pid = ObjectId(plan_id)
        except (InvalidId, TypeError):
            raise HTTPException(401, "Unknown plan or key.")
        p = await ctx.get_db().migration_plans.find_one({"_id": pid})
        g = (p or {}).get("gateway") or {}
        if not p or not gateway.key_ok(request.headers.get(gateway.KEY_HEADER), g.get("key_hash")):
            raise HTTPException(401, "Unknown plan or key.")
        if not (await ctx.get_settings()).get("migration_assistant", True):
            raise HTTPException(403, "The Migration Assistant is turned off; the gateway keeps its last routes.")
        stamp = ctx.now()
        await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {"gateway.last_poll": stamp}})
        return gateway.route_table(await plan_entries(p), gw_targets(g), await learned_paths(p), g.get("version", 0), g.get("force_old", False))

    outer.include_router(public)
    return outer
