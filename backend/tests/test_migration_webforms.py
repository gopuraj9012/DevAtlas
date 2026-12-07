"""Migration assistant phase 5: Web Forms markup model (5.1)."""
from pathlib import Path

from code_index import build_code_index, parse_view
from migration_assistant import webforms

FIXTURE = Path(__file__).parent / "fixtures" / "webforms_shop"
WEB = FIXTURE / "Shop.WebForms"


def _files() -> list[dict]:
    out = []
    for f in sorted(WEB.rglob("*")):
        if f.is_file():
            out.append({"path": "Shop.WebForms/" + f.relative_to(WEB).as_posix(), "content": f.read_text(encoding="utf-8")})
    return out


def test_parse_markup_tree():
    p = webforms.parse_markup((WEB / "Products.aspx").read_text(encoding="utf-8"))
    assert p["directive"] == "Page" and p["directive_attrs"]["masterpagefile"] == "~/Site.Master"
    content = next(n for n in p["tree"] if n["t"] == "control")
    assert content["tag"] == "asp:Content" and content["attrs"]["ContentPlaceHolderID"] == "MainContent"
    grid = next(n for n in content["children"] if n["t"] == "control" and n["name"] == "GridView")
    props = [c["name"] for c in grid["children"] if c["t"] == "prop"]
    assert props == ["Columns", "EmptyDataTemplate"]
    cols = [c["name"] for c in next(c for c in grid["children"] if c["t"] == "prop")["children"] if c["t"] == "control"]
    assert cols == ["BoundField", "BoundField", "TemplateField", "HyperLinkField", "ButtonField"]
    # a code island inside a plain HTML attribute is its own node, and the HTML around it is kept
    tf = next(c for c in next(c for c in grid["children"] if c["t"] == "prop")["children"] if c["t"] == "control" and c["name"] == "TemplateField")
    item = next(c for c in tf["children"] if c["t"] == "prop")
    assert item["name"] == "ItemTemplate"
    kinds = [(n["t"], n.get("kind")) for n in item["children"]]
    assert ("expr", "bind") in kinds and "".join(n.get("text", "") for n in item["children"]).count("<span class='") == 1
    # server comments are dropped; server HTML elements are controls; nested plain tags of the same name do not close them
    m = webforms.parse_markup('<%-- gone --%><div id="a" runat="server"><div>inner</div><p>x</p></div><div>after</div>')
    ctl = m["tree"][0]
    assert ctl["t"] == "control" and ctl["html"] and ctl["id"] == "a"
    assert "".join(n["text"] for n in ctl["children"] if n["t"] == "text") == "<div>inner</div><p>x</p>"
    assert m["tree"][1]["text"] == "<div>after</div>" and "gone" not in str(m["tree"])
    # attribute values may hold %> and >
    t = webforms.parse_markup("""<asp:Label ID="l" runat="server" Text='<%# Eval("A") > 1 ? "x" : "y" %>' /><b>ok</b>""")
    assert t["tree"][0]["attrs"]["Text"].startswith("<%# Eval") and t["tree"][1]["text"] == "<b>ok</b>"


def test_page_model():
    site = webforms.read_site(WEB)
    pages = site["pages"]
    assert set(pages) == {"Contact.aspx", "Default.aspx", "Products.aspx", "Site.Master", "Controls/Cart.ascx"}
    assert site["notes"] == [] and "telerik" in site["prefixes"]
    master = pages["Site.Master"]
    assert master["kind"] == "master" and master["placeholders"] == ["HeadContent", "MainContent"]
    assert master["user_controls"][0]["path"] == "Controls/Cart.ascx"
    contact = pages["Contact.aspx"]
    assert contact["master_path"] == "Site.Master" and contact["master_chain"] == ["Site.Master"] and contact["title"] == "Contact us"
    assert [c["placeholder"] for c in contact["contents"]] == ["HeadContent", "MainContent"]
    assert [f["id"] for f in contact["fields"]] == ["txtName", "txtEmail", "txtAge", "ddlTopic", "txtMessage", "chkCopy", "hfSource"]
    ddl = next(f for f in contact["fields"] if f["id"] == "ddlTopic")
    assert ddl["items"] == [{"value": "order", "text": "An order"}, {"value": "other", "text": "Something else"}]
    v = {x["id"]: x for x in contact["validators"]}
    assert v["rfvName"]["control"] == "txtName" and v["rvAge"]["value_type"] == "Integer" and v["rvAge"]["maximumvalue"] == "120"
    assert v["revEmail"]["validationexpression"].startswith("^[^@")
    assert [(e["control"], e["event"], e["handler"]) for e in contact["events"]] == [("btnSend", "Click", "btnSend_Click"), ("lnkClear", "Click", "lnkClear_Click")]
    products = pages["Products.aspx"]
    ds = products["data_sources"][0]
    assert ds["type"] == "SqlDataSource" and ds["selectcommand"].startswith("SELECT Id, Name") and ds["parameters"][0]["value_type"] == "Boolean"
    stock = [b for b in products["bindings"] if b["container"] == "gvProducts"]
    assert {f["field"] for b in stock for f in b["fields"]} == {"Stock"} and all(b["template"] == "ItemTemplate" for b in stock)
    disc = next(b for b in products["bindings"] if "Discount" in b["code"])
    assert disc["fields"] == [{"fn": "Eval", "field": "Discount", "format": "{0:P0}"}] and disc["container"] == "rptOffers"
    assert [u["type"] for u in products["unmapped"]] == ["telerik:RadGrid"] and products["third_party"][0]["namespace"] == "Telerik.Web.UI"
    assert {(e["control"], e["event"]) for e in products["events"]} == {("ddlCategory", "SelectedIndexChanged"), ("gvProducts", "PageIndexChanging"), ("gvProducts", "RowCommand")}
    s = webforms.summary(products)
    assert s["data_sources"] == ["SqlDataSource"] and s["unmapped"] == ["telerik:RadGrid"] and s["contents"] == ["MainContent"]


def test_view_parser_and_readiness():
    v = parse_view("Shop.WebForms/Contact.aspx", (WEB / "Contact.aspx").read_text(encoding="utf-8"))
    assert v["kind"] == "webform" and v["webforms"]["fields"] == 7 and v["webforms"]["validators"] == 3
    code = build_code_index(_files())
    proj = next(p for p in code["migration"]["projects"] if p["kind"] == "Web Forms app")
    ids = {f["id"]: f for f in proj["findings"]}
    assert ids["webforms-unmapped"]["evidence"][0]["file"] == "Shop.WebForms/Products.aspx"
    assert "telerik:RadGrid" in ids["webforms-unmapped"]["evidence"][0]["text"]
