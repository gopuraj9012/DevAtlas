"""Migration assistant phase 5: Web Forms markup model (5.1)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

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


# ------------------------------------------------------------------ 5.2 Razor Pages skeletons

PROJECTS = [{"path": "Shop.WebForms/Shop.WebForms.csproj", "kind": "Web Forms app"}]


def _generate(tmp_path):
    from migration_assistant import runner
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    state: dict = {}
    res = runner.apply_steps("t-rp", base, "", PROJECTS, ["scaffold", "razor_pages"], [], None, state)
    return base, base / "src.net10" / "Shop.WebForms", res, state


def test_razor_pages_generated(tmp_path):
    base, new, res, state = _generate(tmp_path)
    assert not res[0]["notes"][0].startswith("0 ")
    assert not (new / "Contact.aspx.cs").exists() and (new / "Services/ProductService.cs").is_file()
    contact = (new / "Pages/Contact.cshtml").read_text(encoding="utf-8")
    assert contact.startswith('@page "/Contact.aspx"\n@model Shop.WebForms.Pages.ContactModel')
    assert '@section HeadContent' in contact and '<form method="post">' in contact
    assert 'asp-for="TxtName"' in contact and '<textarea id="txtMessage" asp-for="TxtMessage" rows="5"></textarea>' in contact
    assert 'asp-page-handler="Send"' in contact and 'asp-page-handler="Clear" formnovalidate' in contact
    assert '@if (Model.PhThanksVisible)' in contact and '@Model.LitName' in contact and 'Configuration["AppSettings:Phone"]' in contact
    model = (new / "Pages/Contact.cshtml.cs").read_text(encoding="utf-8")
    assert '[BindProperty, Required(ErrorMessage = "Name is required."), StringLength(80)] public string? TxtName' in model
    assert '[BindProperty, Range(18, 120, ErrorMessage = "Age must be 18 to 120.")] public int? TxtAge' in model
    assert r'RegularExpression(@"^[^@\s]+@[^@\s]+$"' in model and 'new SelectListItem("An order", "order")' in model
    assert "public IActionResult OnPostSend()" in model and "// new ContactService().Send(txtName.Text" in model
    assert "public IActionResult OnPostClear()" in model and "if (!ModelState.IsValid)" not in model.split("OnPostClear")[1]
    products = (new / "Pages/Products.cshtml").read_text(encoding="utf-8")
    assert '@foreach (var item in Model.GvProducts)' in products and '@(string.Format("{0:C}", item.Price))' in products
    assert "<span class='@((int)item.Stock > 0 ? \"in\" : \"out\")'>@(item.Stock)</span>" in products
    assert 'asp-page-handler="AddToCart" asp-route-id="@item.Id"' in products and "?handler=CategorySelectedIndexChanged" in products
    assert '<ul class="offers">@foreach (var item in Model.RptOffers)' in products and "TODO(DevAtlas): telerik:RadGrid (rgLegacy)" in products
    pm = (new / "Pages/Products.cshtml.cs").read_text(encoding="utf-8")
    assert "public IActionResult OnPostAddToCart(string? id)" in pm and "private IEnumerable<dynamic> SdsCategoriesSelect()" in pm
    assert '_configuration.GetConnectionString("Shop")' in pm and "new { active = true }" in pm and "// BindGrid() (line" in pm
    layout = (new / "Pages/Shared/_Site.cshtml").read_text(encoding="utf-8")
    assert "@RenderBody()" in layout and '@await RenderSectionAsync("HeadContent", required: false)' in layout
    assert "<vc:cart></vc:cart>" in layout and "runat" not in layout and "<form" not in layout
    assert (new / "ViewComponents/CartViewComponent.cs").is_file() and "@Model.LitCount" in (new / "Pages/Shared/Components/Cart/Default.cshtml").read_text(encoding="utf-8")
    assert (new / "Pages/_ViewStart.cshtml").read_text(encoding="utf-8").count('"_Site"') == 1
    prog = (new / "Program.cs").read_text(encoding="utf-8")
    assert 'o.Conventions.AddPageRoute("/Default", "");' in prog and "app.MapRazorPages();" in prog and "AddControllers" not in prog
    proj = (new / "Shop.WebForms.csproj").read_text(encoding="utf-8")
    assert 'Include="Dapper"' in proj and 'Include="Microsoft.Data.SqlClient"' in proj
    pages = {p["page"]: p for p in state["razor_pages"]["pages"]}
    assert pages["Contact.aspx"]["handlers"] == ["Clear", "Send"] and pages["Products.aspx"]["todos"] == 1
    from migration_assistant import runner
    again = runner.apply_steps("t-rp2", base, "", PROJECTS, ["razor_pages"], [], None, {})
    assert again[0]["changed"] == []                                                     # running it twice changes nothing


def test_expression_translation():
    from migration_assistant.razor import handler_name, translate_expr
    assert translate_expr('Eval("Price", "{0:C}")', True, set())[0] == 'string.Format("{0:C}", item.Price)'
    assert translate_expr("Item.Name", True, set())[0] == "item.Name"
    assert translate_expr("Page.Title", False, set())[0] == 'ViewData["Title"]'
    assert translate_expr("GetDiscount(Eval(\"Id\"))", True, set())[0] is None              # unknown method: a TODO, not broken code
    assert translate_expr("CustomerName", False, {"CustomerName"}) == ("Model.CustomerName", {"CustomerName"})
    assert translate_expr('Request.QueryString["q"]', False, set())[0] == 'Request.Query["q"]'
    assert handler_name("btnSave", "Click") == "Save" and handler_name("ddlCategory", "SelectedIndexChanged") == "CategorySelectedIndexChanged"


def test_razor_pages_build_and_run(tmp_path):
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK not installed")
    if not re.search(r"^10\.", subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True).stdout, re.M):
        pytest.skip(".NET 10 SDK not installed")
    from migration_assistant import runner
    _, new, _, _ = _generate(tmp_path)
    try:
        out = subprocess.run([dotnet, "build", str(new / "Shop.WebForms.csproj"), "-nologo"], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        pytest.skip("dotnet build timed out (package restore?)")
    text = out.stdout + out.stderr
    if "error NU1" in text:
        pytest.skip("NuGet restore failed (offline?)")
    assert out.returncode == 0, text[-4000:]
    assert " warning " not in text.replace("0 Warning(s)", ""), text[-3000:]
    smoke = runner.smoke_test("t-rp3", tmp_path, new / "Shop.WebForms.csproj")
    assert smoke["ok"] and smoke["title"] == "Home - Shop", smoke
