"""Migration assistant phase 5.5: ViewState, Session, Application and Cache inventory, mapped to their .NET 10 targets."""
import shutil
from pathlib import Path

from migration_assistant import runner
from migration_assistant import state_map as sm

FIXTURES = Path(__file__).parent / "fixtures"
PROJECTS = [{"path": "Shop.WebForms/Shop.WebForms.csproj", "kind": "Web Forms app"}, {"path": "ShopAsp", "kind": "Classic ASP site"}]


def _base(tmp_path) -> Path:
    base = tmp_path / "wt"
    shutil.copytree(FIXTURES / "webforms_shop", base)
    shutil.copytree(FIXTURES / "classic_shop" / "ShopAsp", base / "ShopAsp")
    return base


def _rows(base: Path) -> dict:
    rows = sm.map_projects(base, PROJECTS)[2]["rows"]
    return {(r["app"], r["scope"], r["key"]): r for r in rows}


def test_csharp_accesses():
    text = ('void Page_Load() {\n var n = (int)ViewState["N"];\n ViewState["N"] = n + 1;\n var c = Session["Cart"] as List<int>;\n'
            ' Session.Remove("Flash");\n if (Session["Flash"] == null) {}\n HttpContext.Current.Application["Hits"] = (int)(Application["Hits"] ?? 0) + 1;\n'
            ' Cache.Insert("menu", new List<string>());\n Session["Who"] = null;\n}\n')
    acc = sm.scan_text("A.aspx.cs", text)
    got = [(a["scope"], a["key"], a["access"], a["kind"]) for a in acc]
    assert ("ViewState", "N", "read", "number") in got and ("ViewState", "N", "write", "number") in got
    assert ("Session", "Cart", "read", "collection") in got and ("Session", "Flash", "remove", None) in got and ("Session", "Flash", "read", None) in got
    assert ("Application", "Hits", "write", "number") in got and ("Application", "Hits", "read", "number") in got   # the read inside the assignment is found
    assert ("Cache", "menu", "write", "collection") in got and ("Session", "Who", "remove", None) in got
    assert all(a["method"] == "page_load" and a["line"] >= 2 for a in acc)


def test_vbscript_accesses():
    text = ('<%\nIf Session("User") = "" Then Response.Redirect "login.asp"\nSession("Msg") = "Saved"\nx = Session("Msg")\n'
            'Session.Contents.Remove("Msg")\nIf ok Then Session("Last") = Request.Form("t")\n%>\n<p><%= Application("Visits") %></p>\n')
    got = [(a["scope"], a["key"], a["access"], a["kind"]) for a in sm.scan_text("p.asp", text)]
    assert ("Session", "User", "read", None) in got and ("Session", "User", "write", None) not in got   # `=` inside If compares
    assert ("Session", "Msg", "write", "string") in got and ("Session", "Msg", "remove", None) in got
    assert ("Session", "Last", "write", "string") in got and ("Application", "Visits", "read", None) in got


def test_flash_becomes_tempdata_and_start_only_application_is_config():
    acc = (sm.scan_text("Save.aspx.cs", 'void Save() { Session["Notice"] = "Saved"; Response.Redirect("List.aspx"); }')
           + sm.scan_text("List.aspx.cs", 'void Page_Load() { lbl.Text = (string)Session["Notice"]; Session.Remove("Notice"); }')
           + sm.scan_text("Global.asax.cs", 'protected void Application_Start(object s, EventArgs e) { Application["Name"] = "Shop"; }')
           + sm.scan_text("Home.aspx.cs", 'void Page_Load() { Title = (string)Application["Name"]; ViewState["Grid"] = new DataTable(); }'))
    rows = {r["key"]: r for r in sm.map_keys(acc)}
    assert rows["Notice"]["target"].startswith("TempData") and not rows["Notice"]["review"]
    assert rows["Name"]["target"].startswith("Configuration") and rows["Name"]["at_start"] and not rows["Name"]["review"]
    assert rows["Grid"]["review"] and "collection" in rows["Grid"]["kinds"]


def test_map_projects_on_fixtures(tmp_path):
    base = _base(tmp_path)
    rows = _rows(base)
    wf, asp = "Shop.WebForms", "ShopAsp"
    assert rows[(wf, "ViewState", "Attempts")]["target"].startswith("Hidden field") and rows[(wf, "ViewState", "Attempts")]["kinds"] == ["number"]
    cart = rows[(wf, "Session", "Cart")]
    assert cart["review"] and "JSON" in cart["why"] and cart["kinds"] == ["collection"] and len(cart["reads"]) == 2
    assert rows[(wf, "Session", "UserName")]["target"].startswith("Claims") and "never written" in rows[(wf, "Session", "UserName")]["why"]
    msgs = rows[(wf, "Application", "Messages")]
    assert msgs["at_start"] and msgs["review"] and msgs["target"].startswith("Singleton")
    # classic ASP: includes are scanned in their own file, global.asa start-up vs per-session writes
    assert rows[(asp, "Application", "SiteName")]["target"].startswith("Configuration")
    assert rows[(asp, "Application", "Visits")]["review"]        # bumped in Session_OnStart
    user = rows[(asp, "Session", "User")]
    assert user["target"].startswith("Claims") and "ShopAsp/includes/common.inc:21" in user["reads"]
    assert rows[(asp, "Session", "LastTopic")]["target"].startswith("Session") and not rows[(asp, "Session", "LastTopic")]["review"]
    assert rows[(asp, "Session", "Cart")]["writes"] == ["ShopAsp/global.asa:8"]   # "" in Session_OnStart sets it, it does not remove it
    report = (base / "src.net10" / "STATE-MAP.md").read_text(encoding="utf-8")
    assert "## Shop.WebForms" in report and "## ShopAsp" in report and "**review**" in report and "`Attempts` (Shop.WebForms/Contact.aspx)" in report
    assert sm.map_projects(base, PROJECTS)[0] == []        # same report: nothing changed


def test_runner_step(tmp_path):
    base = _base(tmp_path)
    state: dict = {}
    res = runner.apply_steps("t-sm", base, "", PROJECTS, ["state_map"], [], None, state)
    assert res[0]["changed"] == ["src.net10/STATE-MAP.md"] and "to review" in res[0]["notes"][0]
    assert state["state_map"]["counts"]["ViewState"] == 2 and state["state_map"]["review"] >= 4
    assert not list(base.glob("**/*.bak")) and (base / "Shop.WebForms" / "Contact.aspx.cs").is_file()
