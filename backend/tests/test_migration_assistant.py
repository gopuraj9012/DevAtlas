"""Migration Assistant, phase 0: workspace check, portfolio, plans and work items."""
import pytest

from migration_assistant import workspace
from test_migration import FILES

H = "headers"


@pytest.fixture(scope="module")
def mapped(client, maintainer, db):
    r = client.post("/api/ingest", json={"files": FILES}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    yield {"codebase": cb, "project": r.json()["projects"][0]["slug"]}
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
    for coll in ("migration_plans", "migration_items", "transformation_runs", "parity_results"):
        db[coll].delete_many({})


def test_workspace_status(client, maintainer, member, monkeypatch, tmp_path):
    monkeypatch.setenv("MIGRATION_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("LOCAL_IMPORT_ROOTS", str(tmp_path))
    j = client.get("/api/migration/status", **{H: maintainer[H]}).json()
    assert j["enabled"] is True and j["target_frameworks"] == ["net10.0"]
    assert j["workspace"] == {"path": str(tmp_path / "ws"), "exists": False, "writable": True, "configured": True}
    assert j["local_roots"] == [str(tmp_path.resolve())]
    assert set(j["tools"]) >= {"git", "dotnet_sdks", "net10_sdk", "analyzer"}
    assert j["ready"] == (not j["issues"])
    e = client.get("/api/migration/status", **{H: member[H]}).json()
    assert "workspace" not in e and "local_roots" not in e and set(e["tools"]) >= {"git", "analyzer"}   # no machine paths for engineers
    assert client.get("/api/migration/status").status_code == 401


def test_status_lists_what_to_fix(monkeypatch, tmp_path):
    workspace.tool_versions.cache_clear()
    monkeypatch.setattr(workspace, "tool_versions", lambda: {"git": None, "dotnet_sdks": ["8.0.400"], "net10_sdk": False})
    monkeypatch.setenv("MIGRATION_WORKSPACE", str(tmp_path))
    st = workspace.status([], analyzer_ready=False)
    assert st["ready"] is False and len(st["issues"]) == 4
    assert any("LOCAL_IMPORT_ROOTS" in i for i in st["issues"]) and any(".NET 10 SDK" in i for i in st["issues"]) and any("git" in i for i in st["issues"])


def test_portfolio_and_plans(client, maintainer, member, mapped, db):
    port = client.get("/api/migration/portfolio", **{H: member[H]}).json()
    row = next(r for r in port["codebases"] if r["codebase"] == mapped["codebase"])
    assert row["scored"] and row["legacy_projects"] == 3 and row["plan"] is None and "Web Forms app" in row["kinds"]
    assert port["summary"]["legacy_projects"] >= 3 and port["summary"]["effort_days"][0] <= port["summary"]["effort_days"][1]

    assert client.post("/api/migration/plans", json={"project": mapped["project"]}, **{H: member[H]}).status_code == 403   # engineers read only
    assert client.post("/api/migration/plans", json={"project": "no-such-project"}, **{H: maintainer[H]}).status_code == 404
    assert client.post("/api/migration/plans", json={"project": mapped["project"], "target_framework": "net8.0"}, **{H: maintainer[H]}).status_code == 422
    r = client.post("/api/migration/plans", json={"project": mapped["project"]}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    plan = r.json()
    assert plan["status"] == "draft" and plan["target_framework"] == "net10.0" and plan["baseline"]["blockers"] >= 4 and plan["name"].endswith("to .NET 10")
    assert client.post("/api/migration/plans", json={"project": mapped["project"]}, **{H: maintainer[H]}).status_code == 409
    assert db.audit.find_one({"action": "migration.plan_create", "target": plan["name"]})
    port = client.get("/api/migration/portfolio", **{H: member[H]}).json()
    assert next(r for r in port["codebases"] if r["codebase"] == mapped["codebase"])["plan"]["id"] == plan["id"]

    # work items
    pid = plan["id"]
    item = client.post(f"/api/migration/plans/{pid}/items", json={"title": "Port HomeController", "kind": "entry_point", "wave": 2, "estimate_days": 1.5},
                       **{H: maintainer[H]}).json()
    assert item["status"] == "todo" and item["plan_id"] == pid
    upd = client.patch(f"/api/migration/items/{item['id']}", json={"status": "in_progress", "pr_url": "https://github.com/x/y/pull/1"}, **{H: maintainer[H]})
    assert upd.status_code == 200 and upd.json()["status"] == "in_progress"
    assert client.patch(f"/api/migration/items/{item['id']}", json={"pr_url": "javascript:alert(1)"}, **{H: maintainer[H]}).status_code == 422
    assert client.patch(f"/api/migration/items/{item['id']}", json={"status": "done"}, **{H: member[H]}).status_code == 403
    items = client.get(f"/api/migration/plans/{pid}/items", **{H: member[H]}).json()
    assert [i["title"] for i in items] == ["Port HomeController"]
    got = client.get(f"/api/migration/plans/{pid}", **{H: member[H]}).json()
    assert got["counts"] == {"items": 1, "done": 0, "runs": 0, "parity": 0, "recordings": 0}
    assert client.get(f"/api/migration/plans/{pid}/runs", **{H: member[H]}).json() == []
    assert client.get(f"/api/migration/plans/{pid}/parity", **{H: member[H]}).json() == []
    assert client.patch(f"/api/migration/plans/{pid}", json={"status": "active"}, **{H: maintainer[H]}).json()["status"] == "active"
    assert client.get("/api/migration/plans/not-an-id", **{H: member[H]}).status_code == 404

    d = client.delete(f"/api/migration/plans/{pid}", **{H: maintainer[H]})
    assert d.json() == {"deleted": True, "items": 1, "runs": 0, "parity": 0, "recordings": 0}
    assert db.migration_items.count_documents({}) == 0


def test_owner_switch(client, owner, maintainer, mapped):
    client.put("/api/admin/settings", json={"migration_assistant": False}, **{H: owner[H]})
    try:
        assert client.get("/api/migration/status", **{H: maintainer[H]}).json()["enabled"] is False
        assert client.get("/api/migration/portfolio", **{H: maintainer[H]}).status_code == 403
        assert client.post("/api/migration/plans", json={"project": mapped["project"]}, **{H: maintainer[H]}).status_code == 403
    finally:
        client.put("/api/admin/settings", json={"migration_assistant": True}, **{H: owner[H]})
    assert client.get("/api/migration/portfolio", **{H: maintainer[H]}).status_code == 200
