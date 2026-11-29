"""Analyse without saving, PDF report, confirmed save, and public quick analysis."""
import io
import zipfile

import pytest

import analysis
from test_code_index import FILES as CODE

H = "headers"
FILES = CODE + [
    {"path": "Shop/Shop.sln", "content": "sln"},
    {"path": "Shop/Shop.Web/Shop.Web.csproj", "content": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>'},
]


@pytest.fixture(autouse=True)
def _generous_rate(monkeypatch):
    monkeypatch.setattr(analysis, "PUBLIC_RATE", 1000)
    analysis._hits.clear()


def _counts(db):
    return db.projects.count_documents({}), db.articles.count_documents({}), db.code_meta.count_documents({}), db.audit.count_documents({"action": {"$regex": "^import"}})


def test_analyze_saves_nothing(client, member, db):
    before = _counts(db)
    r = client.post("/api/analyze", json={"files": FILES}, **{H: member[H]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["saved"] is False and j["can_save"] is False and j["analysis_id"]
    res = j["result"]
    assert res["name"] == "Shop" and res["code"]["stats"]["actions"] == 6
    assert any(g["type"] == "HomeController" for g in res["code"]["methods_block"]["groups"])
    assert any(d["title"] == "Shop: code map" for d in res["docs_preview"])
    assert _counts(db) == before  # nothing written


def test_report_pdf_and_isolation(client, member, other_member):
    aid = client.post("/api/analyze", json={"files": FILES}, **{H: member[H]}).json()["analysis_id"]
    pdf = client.get(f"/api/analysis/{aid}/report.pdf", **{H: member[H]})
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content[:5] == b"%PDF-"
    assert "attachment" in pdf.headers["content-disposition"]
    assert client.get(f"/api/analysis/{aid}", **{H: other_member[H]}).status_code == 404  # only the person who ran it
    assert client.get(f"/api/analysis/{aid}/report.pdf").status_code == 401


def test_engineer_cannot_save(client, member):
    aid = client.post("/api/analyze", json={"files": FILES}, **{H: member[H]}).json()["analysis_id"]
    assert client.post(f"/api/analysis/{aid}/save", **{H: member[H]}).status_code == 403


def test_maintainer_confirms_save(client, maintainer, db):
    j = client.post("/api/analyze", json={"files": FILES}, **{H: maintainer[H]}).json()
    assert j["can_save"] is True
    before_meta = db.code_meta.count_documents({})
    r = client.post(f"/api/analysis/{j['analysis_id']}/save", **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    assert r.json()["saved"] is True and r.json()["code"]["codebase"] == "shop"
    assert db.code_meta.count_documents({}) >= max(before_meta, 1)
    assert client.post(f"/api/analysis/{j['analysis_id']}/save", **{H: maintainer[H]}).status_code == 404  # used up


def test_discard(client, member):
    aid = client.post("/api/analyze", json={"files": FILES}, **{H: member[H]}).json()["analysis_id"]
    assert client.delete(f"/api/analysis/{aid}", **{H: member[H]}).json() == {"discarded": True}
    assert client.get(f"/api/analysis/{aid}", **{H: member[H]}).status_code == 404


def test_analyze_requires_login(client):
    assert client.post("/api/analyze", json={"files": FILES}).status_code == 401


def test_public_quick_analysis(client, db):
    before = _counts(db)
    r = client.post("/api/public/analyze", json={"files": FILES})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["can_save"] is False and j["result"]["code"]["stats"]["types"] == 8
    pdf = client.get(f"/api/public/analysis/{j['analysis_id']}/report.pdf")
    assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"
    assert _counts(db) == before


def test_public_zip(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for f in FILES:
            zf.writestr("Shop-main/" + f["path"], f["content"])
    r = client.post("/api/public/analyze/archive", files={"file": ("shop.zip", buf.getvalue(), "application/zip")})
    assert r.status_code == 200, r.text and r.json()["source"]["kind"] == "archive"


def test_public_cannot_be_saved(client, maintainer):
    aid = client.post("/api/public/analyze", json={"files": FILES}).json()["analysis_id"]
    assert client.post(f"/api/analysis/{aid}/save", **{H: maintainer[H]}).status_code == 404  # belongs to nobody


def test_public_size_limit(client, monkeypatch):
    monkeypatch.setattr(analysis, "PUBLIC_MAX_FILES", 5)
    r = client.post("/api/public/analyze", json={"files": FILES})
    assert r.status_code == 413 and "Sign in" in r.json()["detail"]


def test_public_rate_limit(client, monkeypatch):
    monkeypatch.setattr(analysis, "PUBLIC_RATE", 2)
    analysis._hits.clear()
    codes = [client.post("/api/public/analyze", json={"files": FILES}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_public_switch(client, owner):
    client.put("/api/admin/settings", json={"public_analysis": False}, **{H: owner[H]})
    try:
        assert client.get("/api/auth/config").json()["public_analysis"] is False
        assert client.post("/api/public/analyze", json={"files": FILES}).status_code == 403
    finally:
        client.put("/api/admin/settings", json={"public_analysis": True}, **{H: owner[H]})
