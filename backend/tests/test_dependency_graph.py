"""Project dependency graph: references, DLL references, layers (build and migration order), cycles, shared libraries."""
from code_index import build_code_index
from dependency_graph import build_dependency_graph

H = "headers"
OLD = '<Project ToolsVersion="15.0" xmlns="http://schemas.microsoft.com/developer/msbuild/2003"><PropertyGroup><TargetFrameworkVersion>v4.8</TargetFrameworkVersion>'


def proj(name, refs="", asm=None, modern=False):
    head = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework>' if modern else OLD
    return head + (f"<AssemblyName>{asm}</AssemblyName>" if asm else "") + "</PropertyGroup><ItemGroup>" + refs + "</ItemGroup></Project>"


FILES = [
    {"path": "Shop.sln", "content": 'Project("{FAE}") = "Core", "src\\Core\\Core.csproj", "{1}"\nEndProject\nProject("{FAE}") = "Data", "src\\Data\\Data.csproj", "{2}"\nEndProject\n'
                                    'Project("{FAE}") = "Web", "src\\Web\\Web.csproj", "{3}"\nEndProject\n'},
    {"path": "src/Core/Core.csproj", "content": proj("Core", asm="Shop.Core")},
    {"path": "src/Core/A.cs", "content": "namespace Shop.Core { public class A { } }"},
    {"path": "src/Data/Data.csproj", "content": proj("Data", '<ProjectReference Include="..\\Core\\Core.csproj" />')},
    {"path": "src/Data/B.cs", "content": "namespace Shop.Data { public class B { } }"},
    # Web references Data as a project and Core as a built DLL (hidden build order)
    {"path": "src/Web/Web.csproj", "content": proj("Web", '<ProjectReference Include="..\\Data\\Data.csproj" />'
                                                  '<Reference Include="Shop.Core, Version=1.0.0.0"><HintPath>..\\..\\lib\\Shop.Core.dll</HintPath></Reference>'
                                                  '<Reference Include="System.Web" />')},
    {"path": "src/Web/C.cs", "content": "namespace Shop.Web { public class C { } }"},
    # two libraries that reference each other
    {"path": "src/Billing/Billing.csproj", "content": proj("Billing", '<ProjectReference Include="..\\Tax\\Tax.csproj" /><ProjectReference Include="..\\Core\\Core.csproj" />')},
    {"path": "src/Billing/D.cs", "content": "class D { }"},
    {"path": "src/Tax/Tax.csproj", "content": proj("Tax", '<ProjectReference Include="..\\Billing\\Billing.csproj" />')},
    {"path": "src/Tax/E.cs", "content": "class E { }"},
    # a .NET 10 project that still references a .NET Framework library
    {"path": "api/Api.csproj", "content": proj("Api", '<ProjectReference Include="..\\src\\Data\\Data.csproj" />', modern=True)},
    {"path": "api/F.cs", "content": "class F { }"},
]


def test_graph_layers_cycles_and_flags():
    code = build_code_index(FILES)
    g = code["deps"]
    nodes = {n["name"]: n for n in g["nodes"]}
    edges = {(e["from"].split("/")[-1], e["to"].split("/")[-1]): e for e in g["edges"]}
    assert nodes["Shop.Core"]["layer"] == 0 and nodes["Data"]["layer"] == 1 and nodes["Web"]["layer"] == 2
    assert edges[("Web.csproj", "Core.csproj")]["type"] == "assembly" and "Shop.Core.dll" in edges[("Web.csproj", "Core.csproj")]["evidence"]
    assert all("System.Web" not in e["evidence"] for e in g["edges"])   # framework assemblies are not nodes
    assert nodes["Billing"]["in_cycle"] and nodes["Tax"]["in_cycle"] and nodes["Billing"]["layer"] == nodes["Tax"]["layer"] == 1
    assert g["summary"]["cycles"] == [{"projects": ["src/Billing/Billing.csproj", "src/Tax/Tax.csproj"]}]
    assert edges[("Api.csproj", "Data.csproj")]["cross_framework"] is True and g["summary"]["cross_framework"] == 1
    assert nodes["Shop.Core"]["shared"] and nodes["Shop.Core"]["dependents_total"] == 5   # Data, Web, Billing, Tax, Api
    assert g["summary"]["dll_references"] == 1 and g["summary"]["most_depended_on"][0]["name"] == "Shop.Core"
    assert nodes["Web"]["solutions"] == ["Shop.sln"] and nodes["Api"]["solutions"] == []
    assert nodes["Web"]["blocked_by"] == ["src/Core/Core.csproj", "src/Data/Data.csproj"] and nodes["Api"]["family"] == "modern"
    assert nodes["Web"]["score"] is not None and nodes["Web"]["kind"]   # readiness joined in
    assert [o["layer"] for o in g["order"]] == [0, 1, 2]


def test_classic_asp_sites_are_nodes():
    g = build_dependency_graph([], [{"path": "Site", "name": "Site", "kind": "Classic ASP site", "framework": "Classic ASP (VBScript)",
                                     "framework_family": "framework", "score": 20, "band": {"id": "rewrite"}, "effort": None, "lines": 100}])
    assert g["nodes"][0]["id"] == "asp:Site" and g["nodes"][0]["layer"] == 0 and g["summary"]["isolated"] == 1


def test_dependencies_endpoint(client, maintainer, member, db):
    r = client.post("/api/ingest", json={"files": FILES}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = r.json()["projects"][0]["slug"]
    j = client.get(f"/api/projects/{slug}/code/dependencies", **{H: member[H]}).json()
    assert j["summary"]["projects"] == 6 and len(j["order"]) == 3
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": {"$in": [p["name"] for p in r.json()["projects"]]}})
