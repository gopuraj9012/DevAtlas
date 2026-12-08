"""Migration assistant phase 6.2: REST (minimal API) and gRPC options for WCF and ASMX services, plus client notes."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from migration_assistant import corewcf, runner, service_api

FIXTURE = Path(__file__).parent / "fixtures" / "wcf_calc"
WEB = [{"path": "Calc.Web/Calc.Web.csproj", "kind": "WCF service"}]


def _ok(project):
    return True, [], ""


def _base(tmp_path) -> Path:
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    corewcf.convert_services(base, WEB, builder=_ok)
    return base


def _sources():
    return service_api._sources(FIXTURE / "Calc.Web")


def _dotnet():
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK not installed")
    if not re.search(r"^10\.", subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True).stdout, re.M):
        pytest.skip(".NET 10 SDK not installed")


def _built(r):
    if not r["build_ok"] and any(e["code"].startswith("NU1") for e in r["errors"]):
        pytest.skip("NuGet restore failed (offline?)")
    assert r["build_ok"], r["errors"]


def test_read_services():
    svcs = {s["full"]: s for s in service_api.read_services(_sources())}
    calc = svcs["Calc.Web.ICalcService"]
    assert calc["kind"] == "wcf" and calc["impl"] == "Calc.Web.CalcService" and calc["soap_ns"] == "http://contoso.com/calc"
    assert [o["name"] for o in calc["ops"]] == ["Add", "Divide", "GetOrder", "Stats"]
    assert calc["ops"][0]["params"] == [("int", "a"), ("int", "b")] and calc["ops"][0]["ret"] == "int"
    rates = svcs["Calc.Web.LegacyRates"]
    assert rates["kind"] == "asmx" and rates["script"] and rates["soap_ns"] == "http://contoso.com/rates"
    assert [o["name"] for o in rates["ops"]] == ["GetRate", "RecentOrders"]          # NotAWebMethod is not exposed
    assert all(o["web"] for o in next(v for k, v in svcs.items() if k.endswith(".IStatus"))["ops"])                     # [WebGet] is REST already


def test_proto_mapping():
    types = service_api.read_data_types(_sources())
    assert [n for _, n in types["Order"]["fields"]] == ["Id", "Customer", "Total"]
    assert service_api.proto_type("int", types) == ("int32", False)
    assert service_api.proto_type("List<Order>", types) == ("Order", True)
    assert service_api.proto_type("DateTime", types) == ("google.protobuf.Timestamp", False)
    assert service_api.proto_type("decimal", types)[0] == "string"
    svcs = [s for s in service_api.read_services(_sources()) if s["impl"]]
    proto, kept = service_api.proto_file(svcs, types, "Calc.Web.Grpc", "calc_web")
    assert 'option csharp_namespace = "Calc.Web.Grpc";' in proto and "package calc_web;" in proto
    assert 'import "google/protobuf/timestamp.proto";' in proto
    assert "service CalcService {" in proto and "service LegacyRates {" in proto
    assert proto.count("message Order {") == 1                                        # shared by both services
    assert "rpc Stats" not in proto and "repeated Order result = 1;" in proto
    assert [k["op"]["name"] for k in kept["Calc.Web.ICalcService"]] == ["Add", "Divide", "GetOrder"]
    # an op name used by two services gets prefixed messages
    calc = next(x for x in svcs if x["full"] == "Calc.Web.ICalcService")
    twin = [{**calc, "ops": calc["ops"][:1]}, {**calc, "full": "X.IOther", "name": "IOther", "ops": calc["ops"][:1]}]
    p2, _ = service_api.proto_file(twin, types, "N", "n")
    assert "message CalcServiceAddRequest" in p2 and "message OtherAddRequest" in p2


def test_rest_generation():
    types = service_api.read_data_types(_sources())
    svcs = {s["full"]: s for s in service_api.read_services(_sources())}
    cs, routes = service_api.rest_api_cs(svcs["Calc.Web.ICalcService"], types, "Calc.Web.Api")
    assert {(r["verb"], r["route"]) for r in routes} == {("POST", "/api/calc-service/add"), ("POST", "/api/calc-service/divide"),
                                                         ("GET", "/api/calc-service/get-order"), ("POST", "/api/calc-service/stats")}
    assert "catch (global::CoreWCF.FaultException e)" in cs and "public record AddRequest(int A, int B);" in cs
    cs, routes = service_api.rest_api_cs(svcs["Calc.Web.LegacyRates"], types, "Calc.Web.Api")
    assert ("POST", "/LegacyRates.asmx/GetRate") in {(r["verb"], r["route"]) for r in routes if r.get("compat")}
    assert "Results.Json(new { d = s.GetRate(r.Currency) })" in cs
    asmx = service_api.rewrite_asmx((FIXTURE / "Calc.Web/LegacyRates.asmx.cs").read_text(encoding="utf-8"))
    code = "\n".join(x for x in asmx.splitlines() if not x.strip().startswith("//"))
    assert "System.Web" not in code and "[WebMethod]" not in code and "public class LegacyRates" in code


def test_add_apis_files_and_notes(tmp_path):
    base = _base(tmp_path)
    ch, notes, rep = service_api.add_apis(base, WEB, "rest", builder=_ok)
    new = base / "src.net10/Calc.Web"
    assert (new / "Api/CalcServiceApi.cs").is_file() and (new / "Api/LegacyRatesApi.cs").is_file() and (new / "LegacyRates.asmx.cs").is_file()
    assert "src.net10/Calc.Web/SERVICE-CLIENTS.md" in ch and "REST for 2 service(s)" in notes[0]
    ch, notes, rep = service_api.add_apis(base, WEB, "grpc", builder=_ok)
    assert (new / "Protos/calc_web.proto").is_file() and (new / "Grpc/ProtoMap.cs").is_file()
    csproj = (new / "Calc.Web.csproj").read_text(encoding="utf-8")
    assert "Grpc.AspNetCore" in csproj and csproj.count("<Protobuf ") == 1
    prog = (new / "Program.cs").read_text(encoding="utf-8")
    assert prog.count("builder.Services.AddGrpc();") == 1 and "MapGrpcService<Calc.Web.Grpc.CalcServiceRpc>" in prog and "CalcServiceApi.Map(app)" in prog
    md = (new / "SERVICE-CLIENTS.md").read_text(encoding="utf-8")       # both steps in one table
    assert "`POST /api/calc-service/add`" in md and "`calc_web.CalcService/Add`" in md and "ICalcService.Stats" in md
    assert rep["projects"][0]["rpcs"][:1] == ["calc_web.CalcService/Add"]
    assert any("Dictionary" in x for x in rep["projects"][0]["left_out"])
    json.loads((new / service_api.SIDECAR).read_text(encoding="utf-8"))
    # running a step again does not duplicate registrations
    service_api.add_apis(base, WEB, "grpc", builder=_ok)
    assert (new / "Program.cs").read_text(encoding="utf-8").count("builder.Services.AddGrpc();") == 1
    assert (new / "Calc.Web.csproj").read_text(encoding="utf-8").count("<Protobuf ") == 1


def test_needs_net10_project(tmp_path):
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    ch, notes, rep = service_api.add_apis(base, WEB, "rest", builder=_ok)
    assert ch == [] and "run the CoreWCF step" in notes[0]


def test_runner_steps():
    assert runner.STEPS.index("corewcf") < runner.STEPS.index("rest_api") < runner.STEPS.index("grpc_api")
    assert {"rest_api", "grpc_api"} <= runner.NET10_STEPS


def test_rest_build_and_call(tmp_path):
    _dotnet()
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    _built(corewcf.convert_services(base, WEB)[2]["services"][0])
    _built(service_api.add_apis(base, WEB, "rest")[2]["projects"][0])
    from tests.webapp import free_port, serve
    with serve(base / "src.net10/Calc.Web/Calc.Web.csproj", env={"DevAtlas__NetTcpPort": str(free_port())}) as c:
        assert c.post("/api/calc-service/add", json={"a": 2, "b": 40}).json() == 42
        o = c.get("/api/calc-service/get-order", params={"id": 7}).json()
        assert o["id"] == 7 and o["customer"] == "Contoso"
        r = c.post("/api/calc-service/divide", json={"a": 1, "b": 0})
        assert r.status_code == 400 and "Division by zero" in r.text                # the fault, as problem details
        assert c.get("/api/legacy-rates/get-rate", params={"currency": "EUR"}).json() == 1.08
        assert c.post("/LegacyRates.asmx/GetRate", json={"currency": "EUR"}).json() == {"d": 1.08}   # old ASP.NET AJAX caller
        assert len(c.post("/api/legacy-rates/recent-orders", json={"count": 2, "since": "2026-01-01T00:00:00Z"}).json()) == 2
        soap = ('<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><Add xmlns="http://contoso.com/calc"><a>1</a><b>2</b></Add>'
                "</s:Body></s:Envelope>")
        r = c.post("/CalcService.svc", content=soap, headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '"http://contoso.com/calc/ICalcService/Add"'})
        assert "<AddResult>3</AddResult>" in r.text                                       # SOAP clients unchanged


def test_grpc_build(tmp_path):
    _dotnet()
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    _built(corewcf.convert_services(base, WEB)[2]["services"][0])
    _built(service_api.add_apis(base, WEB, "grpc")[2]["projects"][0])
