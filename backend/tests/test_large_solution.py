"""Phase 6.6: a 5,000+ file solution imports, serves its code map and gets a migration plan in reasonable time.

Budgets are several times what a developer laptop takes (import about 15 s, every page under 1 s), so a slow CI machine
passes while a change that makes something quadratic does not.
"""
import time

from tests import synth

H = "headers"
IMPORT_BUDGET = 120
PAGE_BUDGET = 8


def test_large_solution(client, maintainer, db):
    files = synth.solution(52, 32)
    assert len(files) > 5000
    t = time.time()
    r = client.post("/api/ingest", json={"files": files}, **{H: maintainer[H]})
    took = time.time() - t
    assert r.status_code == 200, r.text[:300]
    assert took < IMPORT_BUDGET, f"import took {took:.0f} s"
    j = r.json()
    slug, cb = j["projects"][0]["slug"], j["code"]["codebase"]
    try:
        assert db.code_types.count_documents({"codebase": cb}) > 4000
        for path in ("/code", "/code/entries", "/code/migration", "/code/dependencies", "/code/database", "/code/search?q=Thing1001"):
            t = time.time()
            rr = client.get(f"/api/projects/{slug}{path}", **{H: maintainer[H]})
            assert rr.status_code == 200 and time.time() - t < PAGE_BUDGET, (path, rr.status_code, time.time() - t)
        plan = client.post("/api/migration/plans", json={"project": slug}, **{H: maintainer[H]}).json()
        t = time.time()
        g = client.post(f"/api/migration/plans/{plan['id']}/generate", json={}, **{H: maintainer[H]})
        assert g.status_code == 200 and time.time() - t < PAGE_BUDGET
        items = client.get(f"/api/migration/plans/{plan['id']}/items", **{H: maintainer[H]}).json()
        assert len(items) > 1000
    finally:
        for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
            db[coll].delete_many({"codebase": cb})
        db.projects.delete_many({"codebase": cb})
        db.migration_items.delete_many({})
        db.migration_plans.delete_many({"codebase": cb})
