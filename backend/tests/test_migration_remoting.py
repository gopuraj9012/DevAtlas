"""Migration assistant phase 6.3: .NET Remoting and COM+ documented from the code map, plus a gRPC service skeleton."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from migration_assistant import remoting, runner

FIXTURE = Path(__file__).parent / "fixtures" / "remoting_app"
PROJECTS = [{"path": "Server/Server.csproj"}, {"path": "Billing/Billing.csproj"}, {"path": "Client/Client.csproj"}]


def _ok(project):
    return True, [], ""


def _base(tmp_path) -> Path:
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    return base


def test_read_hosting():
    h = remoting.read_hosting(remoting._workspace_files(FIXTURE))
    servers = {s["type"]: s for s in h["servers"]}
    assert servers["QuoteService"]["uri"] == "Quotes.rem" and servers["QuoteService"]["mode"] == "SingleCall" and servers["QuoteService"]["from"] == "code"
    assert servers["Trading.Server.OrderBook"]["uri"] == "OrderBook.rem" and servers["Trading.Server.OrderBook"]["mode"] == "Singleton"
    assert {(c["kind"], c["port"]) for c in h["channels"]} == {("tcp", 8086), ("http", 8087)}
    assert h["clients"] == [{"type": "IQuoteService", "url": "tcp://localhost:8086/Quotes.rem", "file": "Client/Program.cs", "line": 11, "how": "Activator.GetObject"}]
    # registrations in comments do not count
    h2 = remoting.read_hosting([{"path": "a.cs", "content": '// RemotingConfiguration.RegisterWellKnownServiceType(typeof(X), "x.rem", WellKnownObjectMode.Singleton);'}])
    assert h2["servers"] == []


def test_components_and_callers():
    from code_index import build_code_index
    files = remoting._workspace_files(FIXTURE)
    index = build_code_index([f for f in files if f["path"].endswith(".cs")])
    comps = {c["name"]: c for c in remoting.find_components(index, remoting.read_hosting(files), ["Server", "Billing"])}
    assert set(comps) == {"QuoteService", "OrderBook", "BillingComponent"}
    q = comps["QuoteService"]
    assert q["tech"] == "Remoting" and q["interfaces"] == ["IQuoteService"]
    assert [o["name"] for o in q["ops"]] == ["GetQuote", "History"]            # the InitializeLifetimeService override is not contract
    calls = {(o["name"], x["caller"], x["line"]) for o in q["ops"] for x in o["callers"]}
    assert calls == {("GetQuote", "Trading.Client.Program.Main()", 12), ("History", "Trading.Client.Ticker.Print(string)", 30)}   # through the interface; own calls left out
    assert q["client_sites"][0]["url"] == "tcp://localhost:8086/Quotes.rem"
    b = comps["BillingComponent"]
    assert b["tech"] == "COM+" and [a for a, _ in b["complus"]] == ["Transaction", "ObjectPooling", "JustInTimeActivation", "SecurityRole", "AutoComplete"]
    assert b["ops"][0]["callers"][0]["file"] == "Client/Program.cs"


def test_document_projects(tmp_path):
    base = _base(tmp_path)
    ch, notes, rep = remoting.document_projects(base, PROJECTS, builder=_ok)
    assert "src.net10/REMOTING-COMPLUS.md" in ch and "src.net10/Trading.Server.Grpc/Trading.Server.Grpc.csproj" in ch
    assert [p["project"] for p in rep["projects"]] == ["Server/Server.csproj", "Billing/Billing.csproj"]    # the client hosts nothing
    srv = base / "src.net10/Trading.Server.Grpc"
    proto = (srv / "Protos/trading_server_grpc.proto").read_text(encoding="utf-8")
    assert "service QuoteService {" in proto and "service OrderBook {" in proto and "rpc Snapshot" not in proto and "repeated Quote result = 1;" in proto
    rpc = (srv / "Services/QuoteServiceRpc.cs").read_text(encoding="utf-8")
    assert "TODO: port Trading.Server.QuoteService.GetQuote (Server/QuoteService.cs:9)" in rpc and "StatusCode.Unimplemented" in rpc
    assert '"Urls": "http://localhost:8086"' in (srv / "appsettings.json").read_text(encoding="utf-8")
    assert "app.MapGrpcService<Trading.Server.Grpc.Services.OrderBookRpc>();" in (srv / "Program.cs").read_text(encoding="utf-8")
    bill = (base / "src.net10/Trading.Billing.Grpc/Services/BillingComponentRpc.cs").read_text(encoding="utf-8")
    assert "// COM+ [Transaction]:" in bill
    md = (base / "src.net10/REMOTING-COMPLUS.md").read_text(encoding="utf-8")
    assert "| `Trading.Server.QuoteService` | Remoting | SingleCall at `Quotes.rem` | 2 | 2 |" in md
    assert "`History` from `Trading.Client.Ticker.Print(string)` (Client/Program.cs:30)" in md
    assert "`Snapshot`: type Hashtable cannot be mapped" in md and "`ApplicationActivation(ActivationOption.Server)`" in md and "ContextUtil" in md
    assert "listens on port 8086" in md


def test_nothing_to_do(tmp_path):
    base = _base(tmp_path)
    assert remoting.document_projects(base, [{"path": "Shared/Shared.csproj"}], builder=_ok) == ([], [], {"projects": []})


def test_runner_step():
    assert runner.STEPS.index("grpc_api") < runner.STEPS.index("remoting") and "remoting" in runner.NET10_STEPS


def test_skeleton_builds(tmp_path):
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK not installed")
    if not re.search(r"^10\.", subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True).stdout, re.M):
        pytest.skip(".NET 10 SDK not installed")
    base = _base(tmp_path)
    rep = remoting.document_projects(base, PROJECTS)[2]["projects"]
    for p in rep:
        if not p["build_ok"] and any(e["code"].startswith("NU1") for e in p["errors"]):
            pytest.skip("NuGet restore failed (offline?)")
        assert p["build_ok"], p["errors"]
