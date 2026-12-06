"""/api/migration: the Migration Assistant's service.

Phase 0 serves the workspace check, a portfolio of every mapped codebase with its .NET 10 readiness, and plans with their
work items. Runs and parity results are read-only lists until the runner (phase 2) and the harness (phase 4) write them.
Reading needs a signed-in user; creating and changing plans needs a maintainer or owner; everything that changes is audited.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from . import planner, workspace
from .export import ExportError, create_github_issues, to_csv
from .models import COLLECTIONS, GenerateIn, GithubExportIn, ItemIn, ItemUpdate, PlanIn, PlanUpdate, StrategyOverride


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
            "baseline": p.get("baseline"), "created_at": ctx.iso(p.get("created_at")), "created_by": p.get("created_by"),
            "updated_at": ctx.iso(p.get("updated_at")), "updated_by": p.get("updated_by"),
            "counts": counts or {"items": 0, "done": 0, "runs": 0, "parity": 0},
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
                "parity": await db.parity_results.count_documents({"plan_id": plan_id})}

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
        return plan_out(p, await counts(p["_id"]))

    @router.patch("/plans/{plan_id}")
    async def update_plan(plan_id: str, body: PlanUpdate, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        changes = {k: v for k, v in body.model_dump().items() if v is not None}
        if changes:
            await ctx.get_db().migration_plans.update_one({"_id": p["_id"]}, {"$set": {**changes, "updated_at": ctx.now(), "updated_by": user["name"]}})
            await ctx.audit(user, "migration.plan_update", p["name"], {k: {"from": p.get(k), "to": v} for k, v in changes.items() if p.get(k) != v})
        return plan_out(await load_plan(plan_id), await counts(p["_id"]))

    @router.delete("/plans/{plan_id}")
    async def delete_plan(plan_id: str, user: dict = Depends(ctx.require_maintainer)):
        await enabled()
        p = await load_plan(plan_id)
        db = ctx.get_db()
        removed = {"items": (await db.migration_items.delete_many({"plan_id": p["_id"]})).deleted_count,
                   "runs": (await db.transformation_runs.delete_many({"plan_id": p["_id"]})).deleted_count,
                   "parity": (await db.parity_results.delete_many({"plan_id": p["_id"]})).deleted_count}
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
            "generated_at": stamp, "updated_at": stamp, "updated_by": user["name"]}})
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

    @router.post("/plans/{plan_id}/export/github")
    async def export_github(plan_id: str, body: GithubExportIn, user: dict = Depends(ctx.require_maintainer)):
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
            created, err = await create_github_issues(body.repo, p, items, body.labels)
        except ExportError as e:
            raise HTTPException(e.status, e.detail)
        for item, url in created:
            await db.migration_items.update_one({"_id": item["_id"]}, {"$set": {"issue_url": url, "updated_at": ctx.now(), "updated_by": user["name"]}})
        await ctx.audit(user, "migration.export_github", p["name"], {"repo": body.repo, "created": len(created), "error": err.detail if err else None})
        return {"created": len(created), "skipped": len(items) - len(created), "issues": [u for _, u in created][:50], "error": err.detail if err else None}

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

    # ---------------------------------------------------------------- runs and parity (written by later phases)

    @router.get("/plans/{plan_id}/runs")
    async def list_runs(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        return [{**{k: v for k, v in r.items() if k not in ("_id", "plan_id")}, "id": str(r["_id"])}
                async for r in ctx.get_db().transformation_runs.find({"plan_id": p["_id"]}).sort("started_at", -1).limit(200)]

    @router.get("/plans/{plan_id}/parity")
    async def list_parity(plan_id: str):
        await enabled()
        p = await load_plan(plan_id)
        return [{**{k: v for k, v in r.items() if k not in ("_id", "plan_id")}, "id": str(r["_id"])}
                async for r in ctx.get_db().parity_results.find({"plan_id": p["_id"]}).sort("at", -1).limit(500)]

    return router
