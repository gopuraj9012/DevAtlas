"""Migration assistant phase 6.4: reporting inventory (.rdlc, .rdl, .rpt) with data sources and a recommended target."""
import shutil
from pathlib import Path

from migration_assistant import reporting, runner

FIXTURE = Path(__file__).parent / "fixtures" / "reports_app"
WEB = [{"path": "Web/Web.csproj"}]


def test_read_rdl():
    d = reporting.read_rdl((FIXTURE / "Web/Reports/Inventory.rdl").read_text(encoding="utf-8"))
    assert d["data_sources"][0] == {"name": "StockDb", "provider": "SQL", "connect": "Data Source=sql01;Initial Catalog=Stock;User ID=rpt;Password=***", "shared": ""}
    assert d["data_sources"][1]["shared"] == "/Data Sources/Warehouse"
    lv = d["datasets"][0]
    assert lv["command_type"] == "StoredProcedure" and lv["command"] == "dbo.usp_StockLevels" and lv["fields"] == ["Sku", "OnHand"] and lv["query_parameters"] == ["@WarehouseId"]
    s = reporting.read_rdl((FIXTURE / "Web/Reports/Sales.rdlc").read_text(encoding="utf-8"))
    assert s["custom_code"] and s["subreports"] == ["SalesDetail"] and s["items"]["Chart"] == 1 and s["parameters"] == [{"name": "Year", "type": "Integer"}]
    assert s["datasets"][0]["object_type"].startswith("Shop.Data.SalesRow")


def test_read_rpt():
    d = reporting.read_rpt((FIXTURE / "Web/Reports/Invoice.rpt").read_bytes())
    assert d["ole"] and d["tables"] == ["Invoices", "Customers"] and "Customers.Name" in d["fields"] and d["parameters"] == ["InvoiceNo"]
    assert d["sql"][0].startswith("SELECT InvoiceNo") and d["groups"] == 1
    assert reporting.read_rpt((FIXTURE / "Web/Reports/Packing.rpt").read_bytes())["subreports"] == ["PackingSubreport.rpt"]


def test_usage():
    files = [{"path": p.relative_to(FIXTURE).as_posix(), "content": p.read_text(encoding="utf-8")} for p in FIXTURE.rglob("*") if p.suffix in (".cs", ".aspx")]
    u = {(x["report"], x["how"]): x for x in reporting.find_usage(files)}
    v = u[("Reports/Sales.rdlc", "ReportViewer control (LocalReport)")]
    assert v["file"] == "Web/SalesReport.aspx" and v["data"] == ["SalesData <- odsSales (Shop.Data.SalesRepository.GetSales)"]
    assert u[("~/Reports/SalesDetail.rdlc", "LocalReport.ReportPath")]["data"] == ["Detail <- _repo.GetDetail(id)"]
    inv = u[("~/Reports/Invoice.rpt", "ReportDocument.Load")]
    assert "Secret2" not in str(inv) and 'SetDatabaseLogon("rpt", "***", "sql01", "Billing")' in inv["data"]
    assert ("Reports/Packing.rpt", "CrystalReportSource control") in u


def test_inventory_step(tmp_path):
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    ch, notes, rep = reporting.inventory_projects(base, WEB)
    assert ch == ["src.net10/REPORTS.md"] and "5 report(s)" in notes[0]
    r = {x["file"].rsplit("/", 1)[-1]: x for x in rep["reports"]}
    assert r["Sales.rdlc"]["target"] == "rvcore" and r["Sales.rdlc"]["size"] == "L"
    assert r["SalesDetail.rdlc"]["target"] == "razor" and len(r["SalesDetail.rdlc"]["used_by"]) == 2       # the controller and the parent report
    assert r["Inventory.rdl"]["target"] == "ssrs" and r["Inventory.rdl"]["unused"]
    assert r["Invoice.rpt"]["target"] == "ssrs" and r["Invoice.rpt"]["datasets"] == ["Invoices", "Customers"]
    md = (base / "src.net10/REPORTS.md").read_text(encoding="utf-8")
    assert "Secret1" not in md and "Secret2" not in md and "Password=***" in md
    assert "stored procedure `dbo.usp_StockLevels`" in md and "Custom code: 3 line(s)" in md and "Nothing in the code loads it" in md
    # the inventory never touches the reports themselves
    assert (base / "Web/Reports/Sales.rdlc").read_bytes() == (FIXTURE / "Web/Reports/Sales.rdlc").read_bytes()


def test_missing_and_none(tmp_path):
    base = tmp_path / "wt"
    (base / "App").mkdir(parents=True)
    (base / "App/App.csproj").write_text("<Project />", encoding="utf-8")
    assert reporting.inventory_projects(base, [{"path": "App/App.csproj"}]) == ([], [], {"reports": []})
    (base / "App/Print.cs").write_text('class P { void M() { var d = new ReportDocument(); d.Load("Gone.rpt"); } }', encoding="utf-8")
    rep = reporting.inventory_projects(base, [{"path": "App/App.csproj"}])[2]["reports"]
    assert rep[0]["file"] == "Gone.rpt" and "not in the project" in rep[0]["error"]
    (base / "App/Bad.rdlc").write_text("<Report><DataSets>", encoding="utf-8")
    rep = {x["file"]: x for x in reporting.inventory_projects(base, [{"path": "App/App.csproj"}])[2]["reports"]}
    assert "could not read" in rep["App/Bad.rdlc"]["error"]


def test_runner_step():
    assert runner.STEPS.index("remoting") < runner.STEPS.index("reports") and "reports" in runner.NET10_STEPS
