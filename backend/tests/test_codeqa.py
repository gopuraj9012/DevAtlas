"""Ask the codebase: retrieval, chain ordering, no-AI fallback and the grounded-answer contract."""
import pytest

import server
from code_index import build_code_index
from codeqa import CodeGraph, question_terms
from test_code_index import FILES as BASE

H = "headers"
REPO = {"path": "Shop/Shop.Data/OrderWriter.cs", "content": '''
namespace Shop.Data
{
    public class OrderWriter
    {
        public void Insert(int customerId)
        {
            var sql = "INSERT INTO dbo.Orders (CustomerId, Status) VALUES (@c, 1)";
            SqlHelper.ExecuteNonQuery(sql, customerId);
        }
        public void Archive() { SqlHelper.ExecuteNonQuery("usp_ArchiveOrders"); }
    }
}
'''}
FILES = BASE + [REPO, {"path": "Shop/Shop.sln", "content": "sln"},
                {"path": "Shop/Shop.Web/Shop.Web.csproj", "content": '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>'}]


def _graph():
    idx = build_code_index(FILES)
    return CodeGraph(idx["types"], idx["views"], [])


def _labels(g, nodes):
    out = []
    for kind, key in nodes:
        if kind == "member":
            t, m = g.members[key]
            out.append(f"{t['name']}.{m['name']}")
        else:
            out.append(key.rsplit("/", 1)[-1])
    return out


def test_question_terms():
    terms, intents = question_terms("Where do we write to the Orders table?")
    assert "order" in terms and "write" in intents
    terms, _ = question_terms("What does usp_SaveOrder do?")
    assert {"usp", "save", "order"} <= terms


def test_contact_form_flow_walks_the_chain():
    g = _graph()
    labels = _labels(g, g.collect("What happens when a user submits the Contact form?"))
    for expected in ("HomeController.Contact", "Contact.cshtml", "ContactService.Send", "ContactRepository.Save"):
        assert expected in labels, (expected, labels)


def test_table_question_finds_the_writer():
    g = _graph()
    labels = _labels(g, g.collect("Where do we write to the Orders table?"))
    assert "OrderWriter.Insert" in labels


def test_pack_and_plain_chain():
    g = _graph()
    pack, refs = g.pack("What happens when a user submits the Contact form?")
    assert '"node": "n1"' in pack and "{ return" not in pack  # names and links only
    chain = g.plain_chain(refs)
    layers = [refs[c["node"]]["layer"] for c in chain]
    assert layers.index("View") < layers.index("Controller") < layers.index("DAL")


@pytest.fixture(scope="module")
def shop(client, maintainer):
    r = client.post("/api/ingest", json={"files": FILES}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    return r.json()["projects"][0]["slug"]


def test_ask_without_ai_returns_chain(client, member, shop, monkeypatch, db):
    monkeypatch.setattr(server, "ai_available", lambda *a: False)
    r = client.post(f"/api/projects/{shop}/ask", json={"question": "What happens when a user submits the Contact form?"}, **{H: member[H]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["ai"] is False and "ANTHROPIC_API_KEY" in j["answer"]
    assert j["chain"] and all(c["node"] in j["refs"] for c in j["chain"])
    assert any(ref["label"] == "ContactRepository.Save" for ref in j["refs"].values())
    assert db.ai_usage.count_documents({"project": shop}) >= 1


def test_ask_with_ai_keeps_only_real_nodes(client, member, shop, monkeypatch):
    seen = {}

    async def fake_ai(provider, question, pack, codebase, history, **kw):
        seen["pack"], seen["history"], seen["provider"], seen["kw"] = pack, history, provider, kw
        return ({"answer": "It posts to [n1].", "chain": [{"node": "n1", "step": "form posts"}, {"node": "n999", "step": "invented"}],
                 "related": ["n2", "n404"], "confidence": "high", "follow_ups": ["What validates it?"]},
                {"input_tokens": 10, "output_tokens": 5, "model": "claude-opus-5-5"})

    monkeypatch.setattr(server, "ai_available", lambda *a: True)
    monkeypatch.setattr(server, "ask_ai", fake_ai)
    monkeypatch.setattr(server, "_claude", lambda: object())
    r = client.post(f"/api/projects/{shop}/ask", json={"question": "Where do we write to the Orders table?",
                                                     "history": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]}, **{H: member[H]})
    j = r.json()
    assert j["ai"] is True and j["model"] == "claude-opus-5-5"
    assert [c["node"] for c in j["chain"]] == ["n1"]  # n999 was not in the context pack
    assert "n404" not in j["related"]
    assert "OrderWriter.Insert" in seen["pack"] and len(seen["history"]) == 2
    assert seen["provider"] == "anthropic" and seen["kw"].get("key") is None and j["own_key"] is False


def test_ask_with_own_key_is_used_once_and_never_stored(client, member, shop, monkeypatch, db):
    seen = {}

    async def fake_ai(provider, question, pack, codebase, history, **kw):
        seen["provider"], seen["kw"] = provider, kw
        return ({"answer": "From [n1].", "chain": [], "related": [], "confidence": "medium", "follow_ups": []},
                {"input_tokens": 3, "output_tokens": 2, "model": "gemini-2.5-flash"})

    monkeypatch.setattr(server, "ai_available", lambda *a: False)  # no server key at all
    monkeypatch.setattr(server, "ask_ai", fake_ai)
    secret = "AIzaTEST-not-a-real-key-123"
    r = client.post(f"/api/projects/{shop}/ask", json={"question": "Where do we write to the Orders table?"},
                    headers={**member[H], "X-AI-Provider": "gemini", "X-AI-Key": secret, "X-AI-Model": "gemini-2.5-pro"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["ai"] is True and j["own_key"] is True and j["provider"] == "gemini"
    assert seen["provider"] == "gemini" and seen["kw"]["key"] == secret and seen["kw"]["model"] == "gemini-2.5-pro"
    assert secret not in r.text
    for doc in db.ai_usage.find({"project": shop}):
        assert secret not in str(doc)
    assert db.ai_usage.find_one({"project": shop, "key_source": "user", "provider": "gemini"})


def test_own_key_rules(client, member, owner, shop, monkeypatch):
    q = {"question": "Where do we write to the Orders table?"}
    bad = client.post(f"/api/projects/{shop}/ask", json=q, headers={**member[H], "X-AI-Provider": "ollama", "X-AI-Key": "abc123"})
    assert bad.status_code == 400
    junk = client.post(f"/api/projects/{shop}/ask", json=q, headers={**member[H], "X-AI-Provider": "gemini", "X-AI-Key": "has space"})
    assert junk.status_code == 400
    client.put("/api/admin/settings", json={"allow_user_keys": False}, **{H: owner[H]})
    try:
        off = client.post(f"/api/projects/{shop}/ask", json=q, headers={**member[H], "X-AI-Provider": "gemini", "X-AI-Key": "abc123"})
        assert off.status_code == 403
        assert client.get("/api/auth/config").json()["ai_user_keys"] is False
    finally:
        client.put("/api/admin/settings", json={"allow_user_keys": True}, **{H: owner[H]})


def test_provider_settings(client, owner):
    r = client.put("/api/admin/settings", json={"ai_provider": "ollama", "ai_model": "llama3.1:8b", "ollama_url": "http://127.0.0.1:11434/"}, **{H: owner[H]})
    try:
        assert r.status_code == 200, r.text
        assert r.json()["ollama_url"] == "http://127.0.0.1:11434" and r.json()["ai_provider"] == "ollama"
        cfg = client.get("/api/auth/config").json()
        assert cfg["ai_provider"] == "ollama" and {p["id"] for p in cfg["ai_providers"]} == {"anthropic", "gemini", "ollama"}
        assert client.put("/api/admin/settings", json={"ai_model": "bad model!"}, **{H: owner[H]}).status_code == 400
        assert client.put("/api/admin/settings", json={"ollama_url": "file:///etc/passwd"}, **{H: owner[H]}).status_code == 400
        assert client.put("/api/admin/settings", json={"ai_provider": "openai"}, **{H: owner[H]}).status_code == 422
    finally:
        client.put("/api/admin/settings", json={"ai_provider": "anthropic", "ai_model": ""}, **{H: owner[H]})


def _mock_httpx(monkeypatch, handler):
    import httpx
    from httpx import _client
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _client.AsyncClient(transport=httpx.MockTransport(handler)))


def test_gemini_call_shape(monkeypatch):
    import asyncio
    import json as _json
    import codeqa
    seen = {}

    def handler(req):
        seen["url"], seen["key"], seen["body"] = str(req.url), req.headers.get("x-goog-api-key"), _json.loads(req.content)
        text = "```json\n" + _json.dumps({"answer": "Saved by [n1].", "chain": [{"node": "n1", "step": "writes"}], "related": [], "confidence": "high", "follow_ups": []}) + "\n```"
        return __import__("httpx").Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}],
                                                       "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 4}, "modelVersion": "gemini-x"})

    _mock_httpx(monkeypatch, handler)
    data, usage = asyncio.run(codeqa.ask_ai("gemini", "q?", "PACK", "Shop", [{"role": "assistant", "content": "hi"}, {"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}], key="k-1"))
    assert data["answer"] == "Saved by [n1]." and usage == {"input_tokens": 7, "output_tokens": 4, "model": "gemini-x"}
    assert "key=" not in seen["url"] and seen["key"] == "k-1"
    assert [c["role"] for c in seen["body"]["contents"]] == ["user", "model", "user"]

    _mock_httpx(monkeypatch, lambda req: __import__("httpx").Response(400, json={"error": {"status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}}))
    with pytest.raises(codeqa.QAError) as e:
        asyncio.run(codeqa.ask_ai("gemini", "q?", "PACK", "Shop", [], key="bad"))
    assert e.value.status == 400 and "Your Gemini" in e.value.detail


def test_ollama_call_shape(monkeypatch):
    import asyncio
    import json as _json
    import codeqa
    seen = {}

    def handler(req):
        seen["url"], seen["body"] = str(req.url), _json.loads(req.content)
        return __import__("httpx").Response(200, json={"model": "qwen2.5:7b", "prompt_eval_count": 9, "eval_count": 3,
                                                       "message": {"role": "assistant", "content": _json.dumps({"answer": "ok", "chain": [], "related": [], "confidence": "low", "follow_ups": []})}})

    _mock_httpx(monkeypatch, handler)
    data, usage = asyncio.run(codeqa.ask_ai("ollama", "q?", "PACK", "Shop", [], ollama_url="http://10.0.0.5:11434"))
    assert data["answer"] == "ok" and usage["input_tokens"] == 9
    assert seen["url"] == "http://10.0.0.5:11434/api/chat" and seen["body"]["format"]["type"] == "object" and seen["body"]["messages"][0]["role"] == "system"


def test_ask_switched_off(client, member, owner, shop, monkeypatch):
    monkeypatch.setattr(server, "ai_available", lambda *a: True)
    client.put("/api/admin/settings", json={"ai_enabled": False}, **{H: owner[H]})
    try:
        j = client.post(f"/api/projects/{shop}/ask", json={"question": "Where do we write to the Orders table?"}, **{H: member[H]}).json()
        assert j["ai"] is False and "switched off" in j["answer"]
    finally:
        client.put("/api/admin/settings", json={"ai_enabled": True}, **{H: owner[H]})


def test_ask_needs_code_map_and_login(client, member):
    assert client.post("/api/projects/atlas-core/ask", json={"question": "anything here?"}, **{H: member[H]}).status_code == 404
    assert client.post("/api/projects/atlas-core/ask", json={"question": "anything here?"}).status_code == 401
