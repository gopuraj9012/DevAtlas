"""Classic ASP scanner: pages, includes, functions, COM, SQL, Session, guards, links, and how they feed the rest of DevAtlas."""
from classic_asp import parse_asp, scan_classic_asp
from code_index import build_code_index
from ingest import analyze_upload

H = "headers"

FILES = [
    {"path": "Shop/global.asa", "content": """<SCRIPT LANGUAGE="VBScript" RUNAT="Server">
Sub Application_OnStart
  Application("ConnStr") = "Provider=SQLOLEDB;Data Source=db;Initial Catalog=Shop"
End Sub
Sub Session_OnStart
  Session("UserID") = ""
End Sub
</SCRIPT>"""},
    {"path": "Shop/inc/db.inc", "content": """<%
' shared data helpers
Function GetConn()
  Dim c
  Set c = Server.CreateObject("ADODB.Connection")
  c.Open Application("ConnStr")
  Set GetConn = c
End Function

Function GetOrders(customerId)
  Dim rs
  Set rs = GetConn().Execute("SELECT OrderId, Total FROM Orders WHERE CustomerId = " & customerId)
  Set GetOrders = rs
End Function
%>"""},
    {"path": "Shop/inc/auth.inc", "content": """<%
If Session("UserID") = "" Then
  Response.Redirect "/Shop/login.asp"
End If
%>"""},
    {"path": "Shop/login.asp", "content": """<%@ Language="VBScript" %>
<!-- #include file="inc/db.inc" -->
<%
If Request.Form("user") <> "" Then
  Set rs = GetConn().Execute("SELECT UserID FROM Users WHERE Name = '" & Request.Form("user") & "'")
  Session("UserID") = rs("UserID")
  Response.Redirect "orders.asp"
End If
%>
<form method="post" action="login.asp"><input name="user"></form>"""},
    {"path": "Shop/orders.asp", "content": """<%@ Language="VBScript" %>
<!-- #include virtual="/Shop/inc/auth.inc" -->
<!-- #include file="inc/db.inc" -->
<%
On Error Resume Next
Dim rs, cmd
Set rs = GetOrders(Session("UserID"))
Set cmd = Server.CreateObject("ADODB.Command")
cmd.CommandType = 4
cmd.CommandText = "SaveOrderAudit"
Set pdf = Server.CreateObject("Acme.PdfMaker")   ' in-house COM
Execute(Request("script"))
%>
<a href="order.asp?id=1">Open</a> <a href="logout.asp">Sign out</a>"""},
    {"path": "Shop/order.asp", "content": """<!-- #include virtual="/Shop/inc/auth.inc" -->
<% Server.Transfer "orders.asp" %>"""},
    {"path": "Shop/public/about.asp", "content": "<html><body>About us <% Response.Write Now() %></body></html>"},
]


def test_parse_one_file():
    p = parse_asp("Shop/orders.asp", FILES[4]["content"])
    assert p["kind"] == "asp_page" and p["language"] == "VBScript"
    assert [(i["type"], i["target"]) for i in p["includes"]] == [("virtual", "/Shop/inc/auth.inc"), ("file", "inc/db.inc")]
    assert [c["progid"] for c in p["com"]] == ["ADODB.Command", "Acme.PdfMaker"]
    assert {"kind": "proc", "target": "SaveOrderAudit", "via": "ado", "line": 10} in p["data"]
    assert [d["call"] for d in p["dynamic"]] == ["Execute"] and p["on_error_resume_next"] == 1
    assert {(s["scope"], s["key"], s["access"]) for s in p["session"]} == {("Session", "UserID", "read")}
    assert [(ln["kind"], ln["url"]) for ln in p["links"]] == [("href", "order.asp"), ("href", "logout.asp")]
    login = parse_asp("Shop/login.asp", FILES[3]["content"])
    assert login["sql_injection"] and login["posts"] is True
    assert ("Session", "UserID", "write") in {(s["scope"], s["key"], s["access"]) for s in login["session"]}
    assert {("form", "login.asp"), ("redirect", "orders.asp")} <= {(ln["kind"], ln["url"]) for ln in login["links"]}
    db = parse_asp("Shop/inc/db.inc", FILES[1]["content"])
    assert [(f["name"], f["kind"]) for f in db["functions"]] == [("GetConn", "Function"), ("GetOrders", "Function")]
    assert {"kind": "read", "target": "Orders", "via": "ado", "line": 12} in db["data"]
    assert "shared data helpers" not in str(db)   # comments are dropped


def test_site_resolution():
    m = scan_classic_asp(FILES)
    by = {f["path"]: f for f in m["files"]}
    orders = by["Shop/orders.asp"]
    assert [i["resolved"] for i in orders["includes"]] == ["Shop/inc/auth.inc", "Shop/inc/db.inc"]   # virtual and file includes
    assert orders["guarded_by"] == [{"key": "UserID", "in": "Shop/inc/auth.inc"}]
    assert orders["uses_functions"] == ["GetOrders"]
    assert [ln.get("view_target") for ln in orders["links"]] == ["Shop/order.asp", None]   # logout.asp is not in the import
    assert by["Shop/inc/db.inc"]["functions"][1]["calls"] == ["GetConn"]
    assert {x["path"] for x in by["Shop/inc/db.inc"]["included_by"]} == {"Shop/login.asp", "Shop/orders.asp"}
    site = m["sites"][0]
    assert site["root"] == "Shop" and site["pages"] == 4 and site["global_asa"] and site["com"] == ["Acme.PdfMaker", "ADODB.Command", "ADODB.Connection"]
    assert site["guarded_pages"] == 2 and site["sql_injection"] == 1 and site["dynamic"] == 1


def test_feeds_code_map_entries_db_and_readiness():
    code = build_code_index(FILES)
    assert code["stats"]["asp_pages"] == 4 and code["asp"]["summary"]["com_objects"] == 3
    views = {v["path"]: v for v in code["views"]}
    assert views["Shop/orders.asp"]["kind"] == "classic_asp" and views["Shop/inc/db.inc"]["kind"] == "asp_include"
    assert views["Shop/orders.asp"]["partials"][0]["resolved"] == "Shop/inc/auth.inc"
    ent = {e["label"]: e for e in code["entries"]}
    assert ent["orders.asp"]["routes"] == ["/orders.asp"] and ent["orders.asp"]["auth"]["status"] == "authenticated"
    assert "auth.inc" in ent["orders.asp"]["auth"]["source"]
    assert ent["about.asp"]["auth"]["status"] == "open" and ent["about.asp"]["routes"] == ["/public/about.asp"]
    assert ent["login.asp"]["verbs"] == ["GET", "POST"] and ("global_asax", "global.asa (classic ASP)") in {(e["kind"], e["label"]) for e in code["entries"]}
    objs = {(o["kind"], o["name"]): o for o in code["db"]["objects"]}
    assert {u["label"] for u in objs[("table", "Orders")]["used_by"]} == {"db.inc"}
    assert objs[("procedure", "SaveOrderAudit")]["used_by"][0]["view"] == "Shop/orders.asp"
    proj = next(p for p in code["migration"]["projects"] if p["kind"] == "Classic ASP site")
    ids = {f["id"]: f for f in proj["findings"]}
    assert ids["asp-pages"]["count"] == 4 and ids["asp-com"]["evidence"][0]["text"] == "Acme.PdfMaker"
    assert {"asp-sql-injection", "asp-dynamic", "asp-session", "asp-ado", "asp-on-error"} <= set(ids)
    assert proj["band"]["id"] in ("significant", "rewrite") and proj["name"] == "Shop"


def test_upload_makes_a_project_and_imports(client, maintainer, db):
    up = analyze_upload(FILES)
    assert [(p["name"], p["framework"]) for p in up["projects"]] == [("Shop", "Classic ASP")]
    r = client.post("/api/ingest", json={"files": FILES}, **{H: maintainer[H]})
    assert r.status_code == 200, r.text
    cb = r.json()["code"]["codebase"]
    slug = r.json()["projects"][0]["slug"]
    v = client.get(f"/api/projects/{slug}/code/view", params={"path": "Shop/orders.asp"}, **{H: maintainer[H]}).json()
    assert v["asp"]["guarded_by"][0]["key"] == "UserID"
    assert any(e["kind"] == "classic_asp_page" for e in client.get(f"/api/projects/{slug}/code/entries", **{H: maintainer[H]}).json()["entries"])
    for coll in ("code_types", "code_views", "code_meta", "code_entries", "code_db"):
        db[coll].delete_many({"codebase": cb})
    db.projects.delete_many({"codebase": cb})
    db.articles.delete_many({"project": "Shop"})
