"""Migration assistant phase 4.5: the strangler-fig gateway (route table, generated project, switch/rollback API, config endpoint)."""
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from bson import ObjectId

from migration_assistant import gateway, net10

H = "headers"
FIXTURE = Path(__file__).parent / "fixtures" / "shop_net48"
PROJECTS = [{"path": "Shop.Core/Shop.Core.csproj", "kind": "Class library"},
            {"path": "Shop.Web/Shop.Web.csproj", "kind": "ASP.NET MVC 5 app"},
            {"path": "Shop.Service/Shop.Service.csproj", "kind": "Windows service"}]


def test_template_paths():
    assert gateway._template_path("/Home/About/{id?}") == "/Home/About/{id?}"
    assert gateway._template_path("api/orders/{id:int}") == "/api/orders/{id}"
    assert gateway._template_path("~/files/{*path}") == "/files/{**path}"
    assert gateway._template_path("{controller}/{action}/{id}") is None and gateway._template_path("") is None


def test_route_table():
    entries = [{"entry_id": "a.b", "label": "HomeController.About", "route": "/Home/About/{id?}", "verbs": ["ANY"]},
               {"entry_id": "c", "label": "OrdersController.Get", "route": "api/orders/{id}", "verbs": ["get"]},
               {"entry_id": "d", "label": "Dup", "route": "/api/Orders/{id}", "verbs": ["GET"]},            # same path and verbs: ambiguous, dropped
               {"entry_id": "e", "label": "Conventional", "route": "{controller}/{action}", "verbs": []}]
    learned = {("GET", "/"): "a.b", ("GET", "/home/about"): "a.b"}
    t = gateway.route_table(entries, {"a.b": {"target": "new"}, "c": {"target": "bogus"}}, learned, 7, False)
    assert t["version"] == 7 and t["forceOld"] is False
    by = {r["id"]: r for r in t["routes"]}
    assert by["a.b"] == {"id": "a.b", "label": "HomeController.About", "paths": ["/Home/About/{id?}", "/"], "methods": [], "target": "new"}
    kept = [x for x in ("c", "d") if x in by]
    assert len(kept) == 1 and by[kept[0]]["methods"] == ["GET"] and by[kept[0]]["target"] == "old"   # one of the two, never both
    assert "e" not in by


def test_keys():
    key, hashed = gateway.new_key()
    assert key.startswith("dagw_") and len(key) > 40 and key not in hashed
    assert gateway.key_ok(key, hashed) and not gateway.key_ok(key + "x", hashed) and not gateway.key_ok(None, hashed) and not gateway.key_ok(key, None)
    assert gateway.route_key("a.b") != gateway.route_key("a.c") and "." not in gateway.route_key("a.b")


def test_add_gateway(tmp_path):
    assert gateway.add_gateway(tmp_path, PROJECTS, [], None, "p1")[0] == []
    base = tmp_path / "shop"
    shutil.copytree(FIXTURE, base)
    net10.scaffold(base, PROJECTS)
    entries = [{"entry_id": "h", "label": "HomeController.Index", "route": "/Home/Index/{id?}", "verbs": []}, {"entry_id": "x", "label": "Conv", "route": "{controller}"}]
    changed, notes, targets = gateway.add_gateway(base, PROJECTS, entries, {("GET", "/"): "h"}, "p1", "https://devatlas.example")
    gdir = base / net10.OUT_DIR / gateway.GATEWAY_DIR
    assert targets == ["src.net10/DevAtlas.Gateway/DevAtlas.Gateway.csproj"]
    assert "Yarp.ReverseProxy" in (gdir / "DevAtlas.Gateway.csproj").read_text(encoding="utf-8")
    settings = json.loads((gdir / "appsettings.json").read_text(encoding="utf-8"))["DevAtlas"]["Gateway"]
    assert settings["ConfigUrl"] == "https://devatlas.example/api/migration/gateway-config/p1" and settings["ForceOld"] is False and "Key" not in settings
    routes = json.loads((gdir / gateway.ROUTES_FILE).read_text(encoding="utf-8"))
    assert [r["paths"] for r in routes["routes"]] == [["/Home/Index/{id?}", "/"]] and routes["routes"][0]["target"] == "old"
    assert "Conv" in notes[1]
    (gdir / "appsettings.json").write_text("{}", encoding="utf-8")
    assert gateway.add_gateway(base, PROJECTS, entries, None, "p1")[0] == []     # edited settings and the route cache are kept
    assert "ForceOld" in gateway.PROGRAM_CS and "IsLoopback" in gateway.PROGRAM_CS


def test_runner_gateway_step(tmp_path):
    from migration_assistant import runner
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    state = {"gateway": {"entries": [{"entry_id": "h", "label": "Home", "route": "/"}], "learned": {}, "plan_id": "p1"}}
    res = runner.apply_steps("t-gw", base, "", PROJECTS, ["scaffold", "gateway"], [], None, state)
    assert [r["step"] for r in res] == ["scaffold", "gateway"]
    assert state["net10_targets"][-1] == "src.net10/DevAtlas.Gateway/DevAtlas.Gateway.csproj" and "src.net10/Shop.Web/Shop.Web.csproj" in state["net10_targets"]
    assert state["gateway_out"]["project"] == "src.net10/DevAtlas.Gateway"


def _texts(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8-sig") for p in root.rglob("*")
            if p.is_file() and p.suffix.lower() in (".cs", ".csproj", ".config", ".sln", ".cshtml", ".asax")}


@pytest.fixture(scope="module")
def gw_ctx(client, maintainer, db):
    files = _texts(FIXTURE)
    r = client.post("/api/ingest", json={"files": [{"path": k, "content": v} for k, v in files.items()]}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = next(p["slug"] for p in r.json()["projects"] if p["name"] == "Shop.Web")
    plan = client.post("/api/migration/plans", json={"project": slug}, **{H: maintainer[H]}).json()
    assert client.post(f"/api/migration/plans/{plan['id']}/generate", json={}, **{H: maintainer[H]}).status_code == 200
    yield {"plan": plan}
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
    for coll in ("migration_plans", "migration_items", "transformation_runs", "parity_recordings", "parity_replays", "parity_results", "gateway_requests"):
        db[coll].delete_many({})


def test_gateway_api(client, maintainer, member, owner, gw_ctx, db):
    pid = gw_ctx["plan"]["id"]
    v = client.get(f"/api/migration/plans/{pid}/gateway", **{H: member[H]}).json()
    assert v["version"] == 0 and not v["force_old"] and v["key_hint"] is None and v["replay"] is None and v["routes"]
    home = next(r for r in v["routes"] if r["label"].startswith("HomeController.Index"))
    assert home["target"] == "old" and home["paths"] and home["parity"] is None
    sw = lambda target, who=maintainer: client.post(f"/api/migration/plans/{pid}/gateway/switch", json={"entry_id": home["entry_id"], "target": target}, **{H: who[H]})  # noqa: E731
    ask = lambda who=maintainer, note=None: client.post(f"/api/migration/plans/{pid}/gateway/requests", json={"entry_id": home["entry_id"], "note": note}, **{H: who[H]})  # noqa: E731
    decide = lambda rid, what, who=owner: client.post(f"/api/migration/gateway/requests/{rid}/{what}", json={"note": "ok"}, **{H: who[H]})  # noqa: E731

    def switch_new():   # 4.7: a maintainer requests, an owner approves
        r = ask()
        if r.status_code != 200:
            return r
        rid = next(x for x in r.json()["routes"] if x["entry_id"] == home["entry_id"])["request"]["id"]
        return decide(rid, "approve")

    assert sw("new").status_code == 403                                                  # never in one step
    assert ask(member).status_code == 403
    r = ask()
    assert r.status_code == 400 and "green" in r.json()["detail"]                       # never replayed
    db.parity_replays.insert_one({"plan_id": ObjectId(pid), "status": "succeeded", "started_at": datetime.now(timezone.utc), "rules": {"threshold": 95}, "score": 90.0,
                                  "routes": [{"entry_id": home["entry_id"], "score": 80.0, "green": False, "total": 5, "equal": 4}]})
    assert ask().status_code == 400                                                      # replayed, but not green
    db.parity_replays.insert_one({"plan_id": ObjectId(pid), "status": "succeeded", "started_at": datetime.now(timezone.utc), "rules": {"threshold": 95}, "score": 100.0,
                                  "routes": [{"entry_id": home["entry_id"], "score": 100.0, "green": True, "total": 5, "equal": 5}]})
    r = ask(note="parity 100% for a week")
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["routes"] if x["entry_id"] == home["entry_id"])
    req = row["request"]
    assert row["target"] == "old" and req["status"] == "pending" and req["requested_by"] and r.json()["pending"][0]["id"] == req["id"]
    assert row["history"] == [80.0, 100.0] and r.json()["version"] == 0
    assert ask().status_code == 409                                                      # one request per route
    assert decide(req["id"], "approve", maintainer).status_code == 403                  # only an owner approves
    r = decide(req["id"], "approve")
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["routes"] if x["entry_id"] == home["entry_id"])
    assert row["target"] == "new" and row["switched_by"] and row["request"] is None and r.json()["version"] == 1 and r.json()["on_new"] == 1
    assert r.json()["recent_decisions"][0]["status"] == "approved"
    assert decide(req["id"], "approve").status_code == 409                              # decided already

    # the gateway's own endpoint: no session, only the plan's key
    cfg = f"/api/migration/gateway-config/{pid}"
    assert client.get(cfg).status_code == 401
    assert client.post(f"/api/migration/plans/{pid}/gateway/key", **{H: member[H]}).status_code == 403
    k = client.post(f"/api/migration/plans/{pid}/gateway/key", **{H: maintainer[H]}).json()
    assert k["header"] == gateway.KEY_HEADER and k["config_path"] == cfg
    assert client.get(cfg, headers={gateway.KEY_HEADER: "dagw_wrong"}).status_code == 401
    assert client.get("/api/migration/gateway-config/nope", headers={gateway.KEY_HEADER: k["key"]}).status_code == 401
    t = client.get(cfg, headers={gateway.KEY_HEADER: k["key"]}).json()
    assert t["version"] == 1 and next(x for x in t["routes"] if x["id"] == home["entry_id"])["target"] == "new"
    assert client.get(f"/api/migration/plans/{pid}/gateway", **{H: member[H]}).json()["last_poll"]
    k2 = client.post(f"/api/migration/plans/{pid}/gateway/key", **{H: maintainer[H]}).json()
    assert client.get(cfg, headers={gateway.KEY_HEADER: k["key"]}).status_code == 401      # the old key stops working
    assert "key_hash" not in json.dumps(client.get(f"/api/migration/plans/{pid}/gateway", **{H: member[H]}).json())

    # one-click rollback, then resume
    r = client.post(f"/api/migration/plans/{pid}/gateway/rollback", **{H: maintainer[H]}).json()
    assert r["force_old"] and r["on_new"] == 0 and r["version"] == 2
    t = client.get(cfg, headers={gateway.KEY_HEADER: k2["key"]}).json()
    assert t["forceOld"] and all(x["target"] == "old" for x in t["routes"])
    assert ask().status_code == 409
    r = client.post(f"/api/migration/plans/{pid}/gateway/resume", **{H: maintainer[H]}).json()
    assert not r["force_old"] and r["on_new"] == 0
    assert switch_new().status_code == 200 and sw("old").json()["on_new"] == 0

    # an owner cannot approve their own request; the requester can withdraw it; an owner can reject
    rid = next(x for x in ask(owner).json()["routes"] if x["entry_id"] == home["entry_id"])["request"]["id"]
    assert decide(rid, "approve").status_code == 403
    assert decide(rid, "reject").json()["recent_decisions"][0]["status"] == "cancelled"
    rid = next(x for x in ask().json()["routes"] if x["entry_id"] == home["entry_id"])["request"]["id"]
    assert decide(rid, "reject", member).status_code == 403
    assert decide(rid, "reject").json()["recent_decisions"][0]["status"] == "rejected"
    # parity is checked again at approval time
    rid = next(x for x in ask().json()["routes"] if x["entry_id"] == home["entry_id"])["request"]["id"]
    db.parity_replays.insert_one({"plan_id": ObjectId(pid), "status": "succeeded", "started_at": datetime.now(timezone.utc), "rules": {"threshold": 95}, "score": 60.0,
                                  "routes": [{"entry_id": home["entry_id"], "score": 60.0, "green": False, "total": 5, "equal": 3}]})
    assert decide(rid, "approve").status_code == 400
    acts = {a["action"] for a in db.audit.find({"action": {"$regex": "^migration.gateway"}})}
    assert acts >= {"migration.gateway_switch", "migration.gateway_key", "migration.gateway_rollback", "migration.gateway_resume",
                    "migration.gateway_request", "migration.gateway_approve", "migration.gateway_reject"}
    sw_audit = db.audit.find_one({"action": "migration.gateway_switch", "detail.to": "new"})
    assert sw_audit["detail"]["requested_by"] == maintainer["user"]["name"] and sw_audit["actor_email"] == owner["user"]["email"]   # two people, both recorded


def test_plan_ai_switch(client, maintainer, owner, gw_ctx, db):
    """5.3: AI help is off by default; only an owner switches it, and it is audited."""
    pid = gw_ctx["plan"]["id"]
    p = client.get(f"/api/migration/plans/{pid}", **{H: maintainer[H]}).json()
    assert p["ai_enabled"] is False and "ai_ready" in p
    r = client.put(f"/api/migration/plans/{pid}/ai", json={"enabled": True}, **{H: maintainer[H]})
    assert r.status_code == 403
    r = client.put(f"/api/migration/plans/{pid}/ai", json={"enabled": True}, **{H: owner[H]})
    assert r.status_code == 200 and r.json()["ai_enabled"] is True and r.json()["ai_enabled_by"] == owner["user"]["name"]
    assert db.audit.find_one({"action": "migration.plan_ai", "detail.enabled": True})
    r = client.put(f"/api/migration/plans/{pid}/ai", json={"enabled": False}, **{H: owner[H]})
    assert r.json()["ai_enabled"] is False and r.json()["ai_enabled_by"] is None
