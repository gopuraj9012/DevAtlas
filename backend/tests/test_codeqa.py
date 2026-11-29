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
    monkeypatch.setattr(server, "ai_available", lambda: False)
    r = client.post(f"/api/projects/{shop}/ask", json={"question": "What happens when a user submits the Contact form?"}, **{H: member[H]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["ai"] is False and "ANTHROPIC_API_KEY" in j["answer"]
    assert j["chain"] and all(c["node"] in j["refs"] for c in j["chain"])
    assert any(ref["label"] == "ContactRepository.Save" for ref in j["refs"].values())
    assert db.ai_usage.count_documents({"project": shop}) >= 1


def test_ask_with_ai_keeps_only_real_nodes(client, member, shop, monkeypatch):
    seen = {}

    async def fake_claude(_client, question, pack, codebase, history):
        seen["pack"], seen["history"] = pack, history
        return ({"answer": "It posts to [n1].", "chain": [{"node": "n1", "step": "form posts"}, {"node": "n999", "step": "invented"}],
                 "related": ["n2", "n404"], "confidence": "high", "follow_ups": ["What validates it?"]},
                {"input_tokens": 10, "output_tokens": 5, "model": "claude-opus-5-5"})

    monkeypatch.setattr(server, "ai_available", lambda: True)
    monkeypatch.setattr(server, "ask_claude", fake_claude)
    monkeypatch.setattr(server, "_claude", lambda: object())
    r = client.post(f"/api/projects/{shop}/ask", json={"question": "Where do we write to the Orders table?",
                                                     "history": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]}, **{H: member[H]})
    j = r.json()
    assert j["ai"] is True and j["model"] == "claude-opus-5-5"
    assert [c["node"] for c in j["chain"]] == ["n1"]  # n999 was not in the context pack
    assert "n404" not in j["related"]
    assert "OrderWriter.Insert" in seen["pack"] and len(seen["history"]) == 2


def test_ask_switched_off(client, member, owner, shop, monkeypatch):
    monkeypatch.setattr(server, "ai_available", lambda: True)
    client.put("/api/admin/settings", json={"ai_enabled": False}, **{H: owner[H]})
    try:
        j = client.post(f"/api/projects/{shop}/ask", json={"question": "Where do we write to the Orders table?"}, **{H: member[H]}).json()
        assert j["ai"] is False and "switched off" in j["answer"]
    finally:
        client.put("/api/admin/settings", json={"ai_enabled": True}, **{H: owner[H]})


def test_ask_needs_code_map_and_login(client, member):
    assert client.post("/api/projects/atlas-core/ask", json={"question": "anything here?"}, **{H: member[H]}).status_code == 404
    assert client.post("/api/projects/atlas-core/ask", json={"question": "anything here?"}).status_code == 401
