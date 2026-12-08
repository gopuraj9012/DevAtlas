"""Migration assistant phase 6.1: WCF services onto CoreWCF, keeping contracts and addresses so existing clients keep working."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from migration_assistant import corewcf, runner

FIXTURE = Path(__file__).parent / "fixtures" / "wcf_calc"
PROJECTS = [{"path": "Calc.Web/Calc.Web.csproj", "kind": "WCF service"}, {"path": "Calc.Host/Calc.Host.csproj", "kind": "WCF service"}]
SOAP = '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>{}</s:Body></s:Envelope>'


def _base(tmp_path) -> Path:
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    return base


def _ok(project):
    return True, [], ""


def test_read_service_model():
    sm = corewcf.read_service_model((FIXTURE / "Calc.Web/Web.config").read_text(encoding="utf-8"))
    calc = next(s for s in sm["services"] if s["name"] == "Calc.Web.CalcService")
    assert [e["binding"] for e in calc["endpoints"]] == ["basicHttpBinding", "wsHttpBinding", "wsHttpBinding", "netTcpBinding", "wsDualHttpBinding", "mexHttpBinding"]
    big = sm["bindings"][("basichttpbinding", "big")]
    assert big["attrs"]["maxreceivedmessagesize"] == "1048576" and big["security"] == "None" and big["quotas"]["maxarraylength"] == "65536"
    assert sm["service_behaviors"]["calcBehavior"]["serviceDebug"]["includeExceptionDetailInFaults"] == "true"
    assert any("aspNetCompatibilityEnabled" in n for n in sm["notes"])
    assert corewcf.read_svc('<%@ ServiceHost Language="C#" Service="A.B" Factory="F" %>') == {"service": "A.B", "factory": "F", "code_behind": ""}


def test_contracts_and_rewrite():
    t = corewcf.read_types({"a.cs": 'namespace N { [ServiceContract(Namespace = "http://x/y")] // c\n public interface I { [WebGet] string P(); } '
                                     "public class S : I, IDisposable { } }"})
    assert t["contracts"] == {"N.I": {"name": "I", "web": True}} and t["classes"]["N.S"] == ["I", "IDisposable"]
    new, notes = corewcf.rewrite_source("using System.ServiceModel;\nusing System.ServiceModel.Web;\nusing System.ServiceModel.Activation;\n"
                                        "[AspNetCompatibilityRequirements(RequirementsMode = AspNetCompatibilityRequirementsMode.Allowed)]\n"
                                        "class S { System.ServiceModel.FaultException F; object x = HttpContext.Current; }")
    assert "using CoreWCF;\nusing CoreWCF.Web;\n" in new and "Activation" not in new and "AspNetCompatibility" not in new and "CoreWCF.FaultException F" in new
    assert any("HttpContext.Current" in n for n in notes)


def test_addresses_and_bindings():
    assert corewcf._address("", "http", "Services/A.svc", []) == ("/Services/A.svc", None, [])
    assert corewcf._address("ws", "http", "A.svc", [])[0] == "/A.svc/ws"
    assert corewcf._address("tcp", "net.tcp", None, ["http://localhost:8085/G", "net.tcp://localhost:8095/G"])[:2] == ("/G/tcp", 8095)
    path, port, notes = corewcf._address("http://server1:81/x", "http", None, [])
    assert (path, port) == ("/x", 81) and "server1" in notes[0]
    flags: list[str] = []
    body, _ = corewcf.binding_code("basichttpbinding", {"attrs": {"maxreceivedmessagesize": "99", "receivetimeout": "1.00:10:00", "messageencoding": "Mtom"},
                                                        "security": "Transport", "quotas": {"maxdepth": "64"}}, "BasicHttpBinding", flags, "e")
    assert "new BasicHttpBinding(BasicHttpSecurityMode.Transport);" in body and "b.MaxReceivedMessageSize = 99;" in body
    assert "b.ReceiveTimeout = new TimeSpan(1, 0, 10, 0);" in body and "b.ReaderQuotas.MaxDepth = 64;" in body and "WSMessageEncoding.Mtom" in body and "MTOM" in flags[0]
    assert corewcf.security_mode("wshttpbinding", None) == "message" and corewcf.security_mode("nettcpbinding", None) == "transport"


def test_convert_project(tmp_path):
    base = _base(tmp_path)
    ch, notes, rep = corewcf.convert_services(base, PROJECTS, builder=_ok)
    web = next(s for s in rep["services"] if s["project"] == "Calc.Web/Calc.Web.csproj")
    kept = {(e["address"], e["binding"]) for e in web["endpoints"] if e["supported"]}
    assert kept == {("/CalcService.svc", "basicHttpBinding"), ("/CalcService.svc/ws", "wsHttpBinding"), ("/Calc", "netTcpBinding"),
                    ("/Services/StatusService.svc", "webHttpBinding")}
    left = {e["address"]: e["reason"] for e in web["endpoints"] if not e["supported"]}
    assert set(left) == {"secure", "duplex"} and "Message security" in left["secure"] and "duplex" in left["duplex"]
    assert any("serviceThrottling" in f for f in web["flags"]) and not any("not a [ServiceContract]" in f for f in web["flags"])
    prog = (base / "src.net10/Calc.Web/Program.cs").read_text(encoding="utf-8")
    assert "sb.AddServiceEndpoint<Calc.Web.CalcService, Calc.Web.ICalcService>(Bindings.basicHttpBinding_big(), \"/CalcService.svc\");" in prog
    assert "sb.AddServiceWebEndpoint<Calc.Web.Services.StatusService, Calc.Web.Services.IStatus>(Bindings.webHttpBinding_default(), \"/Services/StatusService.svc\");" in prog
    assert 'UseNetTcp(builder.Configuration.GetValue("DevAtlas:NetTcpPort", 8090))' in prog and "IncludeExceptionDetailInFaults = true" in prog
    assert "metadata.HttpGetEnabled = true;" in prog and "// TODO(DevAtlas): endpoint 'duplex'" in prog
    proj = (base / "src.net10/Calc.Web/Calc.Web.csproj").read_text(encoding="utf-8")
    assert all(f'<PackageReference Include="{p}" Version="{corewcf.CORE_WCF_VERSION}" />' in proj for p in ("CoreWCF.Primitives", "CoreWCF.Http", "CoreWCF.NetTcp", "CoreWCF.WebHttp"))
    assert "System.ServiceModel" not in proj
    svc = (base / "src.net10/Calc.Web/CalcService.svc.cs").read_text(encoding="utf-8")
    assert "using CoreWCF;" in svc and "AspNetCompatibility" not in svc and not (base / "src.net10/Calc.Web/Properties/AssemblyInfo.cs").exists()
    report = (base / "src.net10/Calc.Web/COREWCF.md").read_text(encoding="utf-8")
    assert "| Calc.Web.CalcService | `/CalcService.svc` | basicHttpBinding |" in report and "**left out**" in report
    host = next(s for s in rep["services"] if s["project"] == "Calc.Host/Calc.Host.csproj")
    assert {(e["address"], e["binding"]) for e in host["endpoints"]} == {("/Greeter", "basicHttpBinding"), ("/Greeter/tcp", "netTcpBinding"), ("/pipe", "netNamedPipeBinding")}
    hp = (base / "src.net10/Calc.Host/Program.cs").read_text(encoding="utf-8")
    assert "UseNetNamedPipe" in hp and "8095" in hp and not (base / "src.net10/Calc.Host/Program.cs").read_text(encoding="utf-8").count("new ServiceHost")
    assert '"Urls": "http://localhost:8085"' in (base / "src.net10/Calc.Host/appsettings.json").read_text(encoding="utf-8")


def test_default_endpoint_without_config(tmp_path):
    base = _base(tmp_path)
    (base / "Calc.Web/Web.config").write_text("<configuration />", encoding="utf-8")
    rep = corewcf.convert_services(base, PROJECTS[:1], builder=_ok)[2]["services"][0]
    assert {(e["address"], e["binding"]) for e in rep["endpoints"]} == {("/CalcService.svc", "basicHttpBinding"), ("/Services/StatusService.svc", "basicHttpBinding")}
    assert any("WCF's default" in n for n in rep["notes"])


def test_runner_step(tmp_path):
    base = _base(tmp_path)
    state: dict = {}
    res = runner.apply_steps("t-wcf", base, "", PROJECTS[:1], ["corewcf"], [], None, state)
    assert "endpoint(s) kept" in res[0]["notes"][0] and state["net10_targets"] == ["src.net10/Calc.Web/Calc.Web.csproj"]
    assert state["corewcf"]["services"][0]["services"] == ["Calc.Web.CalcService", "Calc.Web.Services.StatusService"]


def test_corewcf_build_and_call(tmp_path):
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK not installed")
    if not re.search(r"^10\.", subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True).stdout, re.M):
        pytest.skip(".NET 10 SDK not installed")
    base = _base(tmp_path)
    rep = corewcf.convert_services(base, PROJECTS)[2]["services"]
    for r in rep:
        if not r["build_ok"] and any(e["code"].startswith("NU1") for e in r["errors"]):
            pytest.skip("NuGet restore failed (offline?)")
        assert r["build_ok"], r["errors"]
    from tests.webapp import free_port, serve
    with serve(base / "src.net10/Calc.Web/Calc.Web.csproj", env={"DevAtlas__NetTcpPort": str(free_port())}) as c:
        call = lambda op, body, path="/CalcService.svc": c.post(path, content=SOAP.format(body), headers={  # noqa: E731
            "Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"http://contoso.com/calc/ICalcService/{op}"'})
        r = call("Add", '<Add xmlns="http://contoso.com/calc"><a>2</a><b>40</b></Add>')       # an old basicHttp client's request, unchanged
        assert r.status_code == 200 and "<AddResult>42</AddResult>" in r.text
        r = call("GetOrder", '<GetOrder xmlns="http://contoso.com/calc"><id>7</id></GetOrder>')
        assert 'xmlns:a="http://contoso.com/calc/data"' in r.text and "<a:Customer>Contoso</a:Customer>" in r.text and "<a:Total>42.5</a:Total>" in r.text
        r = call("Divide", '<Divide xmlns="http://contoso.com/calc"><a>1</a><b>0</b></Divide>')
        assert r.status_code == 500 and "<faultstring" in r.text and "Cannot divide by zero" in r.text   # typed fault detail, as before
        w = c.get("/CalcService.svc?wsdl")
        assert w.status_code == 200 and "wsdl:definitions" in w.text and "ICalcService" in w.text
        assert c.get("/Services/StatusService.svc/ping").json() == "pong"            # webHttpBinding
