"""Roslyn code model: the adapter into the code map (always), and the real analyzer (when it is built and .NET is installed)."""
import os
from pathlib import Path

import pytest

import roslyn
import server
from code_index import build_code_index

H = "headers"

# A small devatlas.codemodel/1 document, as tools/DevAtlas.Analyzer writes it.
SAVE = "M:Shop.Data.IOrderRepository.Save(Shop.Order)"
SAVE_IMPL = "M:Shop.Data.SqlOrderRepository.Save(Shop.Order)"
SAVE_FAKE = "M:Shop.Data.FakeOrderRepository.Save(Shop.Order)"
MODEL = {
    "schema": "devatlas.codemodel/1",
    "tool": {"name": "devatlas-analyzer", "version": "1.0.0"},
    "source": {"kind": "sln", "name": "Shop.sln"},
    "projects": [{"name": "Shop.Web", "load": "msbuild", "target_frameworks": ["net8.0"], "errors": 0}],
    "stats": {"projects": 1, "projects_msbuild": 1, "calls_in_source": 3, "di_registrations": 1},
    "warnings": [],
    "di": [{"container": "ms", "method": "AddScoped", "service": "Shop.Data.IOrderRepository", "implementation": "Shop.Data.SqlOrderRepository",
            "lifetime": "scoped", "project": "Shop.Web", "file": "Program.cs", "line": 5}],
    "entry_points": [{"kind": "top_level", "id": "Program.cs", "label": "Program.cs", "file": "Program.cs", "line": 1, "project": "Shop.Web"}],
    "types": [
        {"kind": "class", "name": "OrdersController", "namespace": "Shop.Controllers", "full_name": "Shop.Controllers.OrdersController", "file": "Controllers/OrdersController.cs",
         "line": 3, "bases": ["BaseController"], "base_ids": [], "all_bases": ["BaseController", "Controller", "ControllerBase"], "attributes": [], "modifiers": ["public"],
         "members": [
             {"kind": "constructor", "name": ".ctor", "symbol": "M:Shop.Controllers.OrdersController.#ctor(Shop.Data.IOrderRepository)", "line": 5, "modifiers": ["public"],
              "params": [{"name": "repo", "type": "IOrderRepository"}], "facts": {"calls": [], "news": [], "data": [], "strings": []}},
             {"kind": "method", "name": "Create", "symbol": "M:Shop.Controllers.OrdersController.Create(Shop.Order)", "return_type": "IActionResult", "line": 8,
              "modifiers": ["public"], "attributes": [{"name": "HttpPost", "args": []}], "params": [{"name": "order", "type": "Order"}],
              "facts": {"calls": [
                  {"name": "Save", "recv_kind": "ident", "recv": "_repo", "argc": 1, "line": 9, "target": SAVE, "target_type": "Shop.Data.IOrderRepository", "in_source": True},
                  {"name": "RedirectToAction", "recv_kind": "none", "recv": "", "strings": ["Index"], "argc": 1, "line": 10,
                   "target": "M:Microsoft.AspNetCore.Mvc.ControllerBase.RedirectToAction(System.String)", "target_type": "Microsoft.AspNetCore.Mvc.ControllerBase", "in_source": False},
                  {"name": "LogInformation", "recv_kind": "ident", "recv": "_log", "argc": 1, "line": 9, "target": "M:Microsoft.Extensions.Logging.LoggerExtensions.LogInformation",
                   "target_name": "LoggerExtensions.LogInformation", "target_type": "Microsoft.Extensions.Logging.LoggerExtensions", "in_source": False}],
                  "news": [], "data": [], "strings": []}},
             {"kind": "method", "name": "Index", "symbol": "M:Shop.Controllers.OrdersController.Index", "return_type": "IActionResult", "line": 12, "modifiers": ["public"],
              "params": [], "facts": {"calls": [], "news": [], "data": [], "strings": []}},
         ]},
        {"kind": "interface", "name": "IOrderRepository", "namespace": "Shop.Data", "full_name": "Shop.Data.IOrderRepository", "file": "Data/IOrderRepository.cs", "line": 2,
         "bases": [], "base_ids": [], "all_bases": [], "attributes": [], "modifiers": ["public"],
         "members": [{"kind": "method", "name": "Save", "symbol": SAVE, "return_type": "void", "line": 3, "modifiers": [], "params": [{"name": "o", "type": "Order"}]}]},
        {"kind": "class", "name": "SqlOrderRepository", "namespace": "Shop.Data", "full_name": "Shop.Data.SqlOrderRepository", "file": "Data/SqlOrderRepository.cs", "line": 2,
         "bases": ["IOrderRepository"], "base_ids": ["Shop.Data.IOrderRepository"], "all_bases": ["IOrderRepository"], "attributes": [], "modifiers": ["public"],
         "members": [{"kind": "method", "name": "Save", "symbol": SAVE_IMPL, "implements": SAVE, "return_type": "void", "line": 4, "modifiers": ["public"],
                      "params": [{"name": "o", "type": "Order"}],
                      "facts": {"calls": [], "news": [], "data": [{"kind": "write", "target": "OrderLines", "via": "ef", "line": 6}],
                                "strings": [{"text": "INSERT INTO Orders (Id) VALUES (@id)", "line": 5}]}}]},
        {"kind": "class", "name": "FakeOrderRepository", "namespace": "Shop.Data", "full_name": "Shop.Data.FakeOrderRepository", "file": "Tests/FakeOrderRepository.cs", "line": 2,
         "bases": ["IOrderRepository"], "base_ids": ["Shop.Data.IOrderRepository"], "all_bases": ["IOrderRepository"], "attributes": [], "modifiers": ["public"],
         "members": [{"kind": "method", "name": "Save", "symbol": SAVE_FAKE, "return_type": "void", "line": 3, "modifiers": ["public"], "params": [{"name": "o", "type": "Order"}],
                      "facts": {"calls": [], "news": [], "data": [], "strings": []}}]},
    ],
}
VIEWS = [{"path": "Views/Orders/Index.cshtml", "content": '<form asp-controller="Orders" asp-action="Create" method="post"></form>'}]


def _member(code, type_name, name):
    t = next(t for t in code["types"] if t["name"] == type_name)
    return t, next(m for m in t["members"] if m["name"] == name)


def test_model_feeds_the_code_map():
    code = build_code_index(VIEWS, roslyn=MODEL)
    assert code["stats"]["engine"] == "roslyn" and code["stats"]["di_registrations"] == 1
    ctrl, create = _member(code, "OrdersController", "Create")
    assert ctrl["layer"] == "Controller"  # BaseController : Controller, known only from Roslyn's all_bases
    save = next(c for c in create["calls"] if c["label"] == "_repo.Save()")
    assert save["confidence"] == "interface" and save["via"] == "Shop.Data.IOrderRepository.Save(Order)"
    # the DI-registered implementation is used; the fake one that DI never hands out is not
    assert save["targets"] == ["Shop.Data.IOrderRepository.Save(Order)", "Shop.Data.SqlOrderRepository.Save(Order)"]
    assert [r["kind"] for r in create["results"]] == ["redirect_action"]
    log = next(c for c in create["calls"] if c["label"] == "_log.LogInformation()")
    assert log["confidence"] == "external" and log["api"] == "LoggerExtensions.LogInformation"
    _, impl = _member(code, "SqlOrderRepository", "Save")
    assert {(d["kind"], d["target"]) for d in impl["data_access"]} == {("write", "Orders"), ("write", "OrderLines")}
    assert any(c["label"] == "OrdersController.Create" for c in impl["called_by"])
    _, idx = _member(code, "OrdersController", "Index")
    assert idx["is_action"]
    sql = next(t for t in code["types"] if t["name"] == "SqlOrderRepository")
    assert sql["registered_as"][0]["service"] == "Shop.Data.IOrderRepository"
    assert code["model"]["di"][0]["implementation"] == "Shop.Data.SqlOrderRepository" and code["model"]["entry_points"]


def test_uploads_are_analysed_source_only(monkeypatch):
    seen = {}

    def fake(path, restore=False, timeout=0, source_only=False):
        seen["source_only"], seen["restore"] = source_only, restore
        seen["files"] = sorted(p.relative_to(path).as_posix() for p in Path(path).rglob("*") if p.is_file())
        return MODEL

    monkeypatch.setattr(roslyn, "analyze_path", fake)
    monkeypatch.setattr(roslyn, "available", lambda: True)
    files = [{"path": "Shop/Shop.csproj", "content": "<Project Sdk=\"Microsoft.NET.Sdk\" />"}, {"path": "Shop/A.cs", "content": "class A {}"},
             {"path": "Shop/Views/x.cshtml", "content": "<p/>"}, {"path": "../evil.cs", "content": "class E {}"}]
    code = roslyn.code_index_for(files)
    assert seen == {"source_only": True, "restore": False, "files": ["Shop/A.cs", "Shop/Shop.csproj"]}
    assert code["stats"]["engine"] == "roslyn"


def test_falls_back_to_tree_sitter(monkeypatch):
    monkeypatch.setattr(roslyn, "available", lambda: False)
    code = roslyn.code_index_for([{"path": "A.cs", "content": "namespace N { class A { void M() {} } }"}])
    assert code["stats"]["engine"] == "tree-sitter" and "not available" in code["stats"]["engine_note"]


def test_local_import_is_off_by_default_and_fenced(client, maintainer, member, monkeypatch, tmp_path):
    r = client.post("/api/analyze/local", json={"path": str(tmp_path)}, **{H: maintainer[H]})
    assert r.status_code == 403 and "LOCAL_IMPORT_ROOTS" in r.json()["detail"]
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setenv("LOCAL_IMPORT_ROOTS", str(allowed))
    outside = client.post("/api/analyze/local", json={"path": str(tmp_path)}, **{H: maintainer[H]})
    assert outside.status_code == 403
    sneaky = client.post("/api/analyze/local", json={"path": str(allowed / ".." )}, **{H: maintainer[H]})
    assert sneaky.status_code == 403
    assert client.post("/api/analyze/local", json={"path": str(allowed)}, **{H: member[H]}).status_code == 403   # engineers can't read server paths
    assert client.get("/api/local/config", **{H: maintainer[H]}).json()["enabled"] is True


# ---------------------------------------------------------------- the real analyzer

SAMPLE = {
    "Shop.sln": None,  # written below with the project entry
    "Shop/Shop.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework><OutputType>Library</OutputType></PropertyGroup></Project>',
    "Shop/Order.cs": "namespace Shop { public record Order(int Id, decimal Total); }",
    "Shop/Data/IOrderRepository.cs": "namespace Shop.Data { public interface IOrderRepository { void Save(Order o); void Save(Order o, bool flush); } }",
    "Shop/Data/SqlOrderRepository.cs": """namespace Shop.Data {
public class SqlOrderRepository : IOrderRepository {
    public void Save(Order o) { Run("INSERT INTO Orders (Id, Total) VALUES (@id, @total)"); }
    public void Save(Order o, bool flush) { Save(o); }
    void Run(string sql) { }
} }""",
    "Shop/Services/OrderService.cs": """using Shop.Data;
namespace Shop.Services {
public class OrderService {
    private readonly IOrderRepository _repo;
    public OrderService(IOrderRepository repo) { _repo = repo; }
    public void Place(Order o) { _repo.Save(o, true); var copy = new Order(o.Id, o.Total); }
} }""",
    "Shop/Startup.cs": """namespace Shop {
public static class Startup {
    public static void Register(IServiceCollection services) { services.AddScoped<Shop.Data.IOrderRepository, Shop.Data.SqlOrderRepository>(); }
} }""",
}


@pytest.fixture
def analyzer(monkeypatch):
    monkeypatch.delenv("ROSLYN_DISABLED", raising=False)
    roslyn.analyzer_command.cache_clear()
    if not roslyn.available():
        roslyn.analyzer_command.cache_clear()
        pytest.skip("Roslyn analyzer not built or .NET SDK missing")
    yield
    roslyn.analyzer_command.cache_clear()


def _write_sample(root: Path):
    for rel, text in SAMPLE.items():
        if text is None:
            continue
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / "Shop.sln").write_text(
        "Microsoft Visual Studio Solution File, Format Version 12.00\n"
        'Project("{9A19103F-16F7-4668-BE54-9A1E7A4F7556}") = "Shop", "Shop\\Shop.csproj", "{11111111-1111-1111-1111-111111111111}"\nEndProject\n', encoding="utf-8")


@pytest.mark.parametrize("source_only", [True, False])
def test_real_analyzer(analyzer, tmp_path, source_only):
    _write_sample(tmp_path)
    model = roslyn.analyze_path(tmp_path / "Shop.sln", source_only=source_only)
    assert model["schema"] == "devatlas.codemodel/1"
    assert model["projects"][0]["load"] == ("source-only" if source_only else "msbuild")
    di = model["di"]
    assert di and di[0]["service"] == "Shop.Data.IOrderRepository" and di[0]["implementation"] == "Shop.Data.SqlOrderRepository" and di[0]["lifetime"] == "scoped"
    files = [{"path": p.relative_to(tmp_path).as_posix(), "content": p.read_text(encoding="utf-8")} for p in tmp_path.rglob("*.cs")]
    code = build_code_index(files, roslyn=model)
    _, place = _member(code, "OrderService", "Place")
    save = next(c for c in place["calls"] if c["label"] == "_repo.Save()")
    # overloads are told apart by the compiler: the 2-argument Save, then its registered implementation
    assert save["targets"] == ["Shop.Data.IOrderRepository.Save(Order,bool)", "Shop.Data.SqlOrderRepository.Save(Order,bool)"], save
    new_order = next(c for c in place["calls"] if c["label"].startswith("new Order"))
    assert new_order["creates"] == "Shop.Order"
    impl_t, impl = next((t, m) for t in code["types"] if t["name"] == "SqlOrderRepository" for m in t["members"] if m["name"] == "Save" and len(m["params"]) == 1)
    assert impl["data_access"] == [{"kind": "write", "target": "Orders", "via": "sql", "line": 3}]
    assert impl_t["registered_as"][0]["lifetime"] == "scoped"


def test_local_import_end_to_end(analyzer, client, maintainer, monkeypatch, tmp_path, db):
    _write_sample(tmp_path)
    monkeypatch.setenv("LOCAL_IMPORT_ROOTS", str(tmp_path))
    r = client.post("/api/analyze/local", json={"path": str(tmp_path / "Shop.sln")}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result"]["engine"] == "roslyn"
    saved = client.post(f"/api/analysis/{body['analysis_id']}/save", **{H: maintainer[H]})
    assert saved.status_code == 200, saved.text
    cb = saved.json()["code"]["codebase"]
    meta = db.code_meta.find_one({"codebase": cb})
    assert meta["stats"]["engine"] == "roslyn" and meta["model"]["di"][0]["implementation"] == "Shop.Data.SqlOrderRepository"
    assert meta["model"]["projects"][0]["load"] == "msbuild"
    for coll in ("code_types", "code_views", "code_meta"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": "Shop"})
    assert os.environ.get("LOCAL_IMPORT_ROOTS") == str(tmp_path)
