"""Migration assistant phase 5.3: Web Forms code-behind translated into Razor page models."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from migration_assistant import ai as ai_mod
from migration_assistant import codebehind, runner

FIXTURE = Path(__file__).parent / "fixtures" / "webforms_shop"
PROJECTS = [{"path": "Shop.WebForms/Shop.WebForms.csproj", "kind": "Web Forms app"}]


def _scaffold(tmp_path) -> Path:
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    runner.apply_steps("t-cb", base, "", PROJECTS, ["scaffold", "razor_pages"], [], None, {})
    return base


def _ok(project):
    return True, [], ""


def test_read_class():
    cs = (FIXTURE / "Shop.WebForms/Products.aspx.cs").read_text(encoding="utf-8")
    info = codebehind.read_class(cs, "Shop.WebForms.Products")
    assert [m["name"] for m in info["methods"]] == ["Page_Load", "BindGrid", "ddlCategory_SelectedIndexChanged", "gvProducts_PageIndexChanging", "gvProducts_RowCommand"]
    bind = info["methods"][1]
    assert bind["ret"] == "void" and bind["params"] == "" and "gvProducts.DataBind();" in bind["body"]
    assert "private readonly ProductService service" in info["members"] and "Shop.WebForms.Services" in info["usings"]


def test_rules_translation(tmp_path):
    base = _scaffold(tmp_path)
    ch, notes, rep = codebehind.translate_projects(base, PROJECTS, builder=_ok)
    new = base / "src.net10/Shop.WebForms"
    assert rep["translated"] == 11 and rep["stubbed"] == 0 and rep["ai"] == 0 and rep["projects"][0]["build_ok"]
    contact = (new / "Pages/Contact.cshtml.cs").read_text(encoding="utf-8")
    assert "public class ContactModel : WebFormsPageModel" in contact
    assert 'TxtName = Session.Get<string>("UserName") ?? "";' in contact                     # typed Session read
    assert 'ViewState["Attempts"] = ViewState.Get<int>("Attempts") + 1;' in contact          # typed ViewState read
    assert "if (!ModelState.IsValid)" in contact and "Page.IsValid" not in contact
    assert '{ RedirectTo("~/Contact.aspx"); return; }' in contact
    assert "LitName = System.Net.WebUtility.HtmlEncode((TxtName ?? \"\"));" in contact and "PnlFormVisible = false;" in contact
    assert "[ViewState] public bool PnlFormVisible" in contact and "[BindProperty, Required" in contact
    # OnPost runs Page_Load, stops on validation, then the old handler
    send = contact[contact.index("public IActionResult OnPostSend()"):contact.index("public IActionResult OnPostClear()")]
    assert send.index("Page_Load(this") < send.index("ModelState.IsValid") < send.index("btnSend_Click(this")
    assert "// DevAtlas: btnSend_Click from Contact.aspx.cs line 18 (rules)" in contact
    products = (new / "Pages/Products.cshtml.cs").read_text(encoding="utf-8")
    assert "private readonly ProductService service = new ProductService();" in products
    assert "GvProducts = __all.Skip(GvProductsPage * GvProductsPageSize)" in products and "GvProductsPage = e.NewPageIndex;" in products
    assert "var id = Convert.ToInt32(e.CommandArgument);" in products                         # DataKeys[...] -> the row's key
    assert 'gvProducts_RowCommand(this, new WebFormsEventArgs { CommandName = "AddToCart", CommandArgument = id });' in products
    assert "DdlCategoryItems = (service.Categories())" in products and "\n\n\n" not in products
    cart = (new / "ViewComponents/CartViewComponent.cs").read_text(encoding="utf-8")
    assert "class CartViewComponent : WebFormsViewComponent" in cart and 'Session.Get<List<int>>("Cart")' in cart
    assert (new / codebehind.HELPER_FILE).read_text(encoding="utf-8") == codebehind.WEBFORMS_CS
    assert '<input type="hidden" name="__DEVATLASSTATE" value="@Model.SaveViewState()" />' in (new / "Pages/Contact.cshtml").read_text(encoding="utf-8")
    assert "@using DevAtlas.Migration" in (new / "Pages/_ViewImports.cshtml").read_text(encoding="utf-8")
    prog = (new / "Program.cs").read_text(encoding="utf-8")
    assert "AddSingleton<DevAtlas.Migration.ApplicationState>()" in prog and "app.UseSession();" in prog and prog.count("AddSession(") == 1
    # twice: nothing changes
    ch2, _, _ = codebehind.translate_projects(base, PROJECTS, builder=_ok)
    assert ch2 == []


def _failing_builder(new: Path, bad: set[str], calls: list):
    """A fake dotnet build: an error inside each method named in `bad` whose code is not a stub."""
    def build(project):
        calls.append(1)
        errs = []
        for f in (new / "Pages").glob("*.cshtml.cs"):
            lines = f.read_text(encoding="utf-8").split("\n")
            for i, line in enumerate(lines, 1):
                m = re.match(r"\s*// DevAtlas: (\w+) .*\((rules|AI[^)]*\)?)\)$", line)
                if m and m.group(1) in bad and not (m.group(2).startswith("AI") and "KEEP" in "\n".join(lines[i:i + 8])):
                    errs.append({"file": f.relative_to(new).as_posix(), "line": i + 3, "code": "CS0103", "message": "The name 'x' does not exist"})
        return not errs, errs, ""
    return build


def test_compile_loop_reverts_to_stubs(tmp_path):
    base = _scaffold(tmp_path)
    new = base / "src.net10/Shop.WebForms"
    calls: list = []
    ch, notes, rep = codebehind.translate_projects(base, PROJECTS, builder=_failing_builder(new, {"btnSend_Click"}, calls))
    assert rep["stubbed"] == 1 and rep["translated"] == 10 and rep["projects"][0]["build_ok"] and len(calls) == 2
    contact = (new / "Pages/Contact.cshtml.cs").read_text(encoding="utf-8")
    assert "// DevAtlas: btnSend_Click from Contact.aspx.cs line 18 (stub)" in contact
    assert "// TODO(DevAtlas): the rules could not translate this so that it compiles. The old code:" in contact
    assert "btnSend_Click(this, WebFormsEventArgs.Empty);" in contact                       # OnPostSend still calls it
    assert any("1 left as stubs" in n for n in notes)


def test_ai_fills_stubs_only_when_given(tmp_path, monkeypatch):
    base = _scaffold(tmp_path)
    new = base / "src.net10/Shop.WebForms"
    sent: list[str] = []

    def fake(cfg, system, prompt, max_tokens=6000):
        sent.append(prompt)
        return ("```csharp\nprivate void btnSend_Click(object? sender, WebFormsEventArgs e)\n{\n    // KEEP\n    LitName = TxtName;\n}\n```",
                {"model": "fake-1", "input_tokens": 10, "output_tokens": 5})

    monkeypatch.setattr(ai_mod, "complete", fake)
    # AI off: never called
    codebehind.translate_projects(base, PROJECTS, None, builder=_failing_builder(new, {"btnSend_Click"}, []))
    assert sent == []
    ch, notes, rep = codebehind.translate_projects(base, PROJECTS, {"provider": "anthropic"}, builder=_failing_builder(new, {"btnSend_Click"}, []))
    assert len(sent) == 1 and "Method to translate:" in sent[0] and "btnSend_Click" in sent[0]
    assert rep["ai"] == 1 and rep["stubbed"] == 0 and rep["ai_usage"]["calls"] == 1
    contact = (new / "Pages/Contact.cshtml.cs").read_text(encoding="utf-8")
    assert "// DevAtlas: btnSend_Click from Contact.aspx.cs line 18 (AI (fake-1))" in contact
    assert "// AI-generated by DevAtlas" in contact and "LitName = TxtName;" in contact and "// end of AI-generated code" in contact
    assert any(n.startswith("AI (fake-1): 1 call(s)") for n in notes)


def test_ai_answer_that_does_not_compile_is_dropped(tmp_path, monkeypatch):
    base = _scaffold(tmp_path)
    new = base / "src.net10/Shop.WebForms"
    sent: list[str] = []
    monkeypatch.setattr(ai_mod, "complete", lambda cfg, s, p, max_tokens=0: (sent.append(p), ("```csharp\nvoid btnSend_Click(object? sender, WebFormsEventArgs e)\n{\n    Nope();\n}\n```", {"model": "m"}))[1])
    ch, notes, rep = codebehind.translate_projects(base, PROJECTS, {"provider": "ollama"}, builder=_failing_builder(new, {"btnSend_Click"}, []))
    assert len(sent) == 2 and "did not compile" in sent[1]                                  # one retry, with the errors
    assert rep["ai"] == 0 and rep["stubbed"] == 1 and rep["projects"][0]["build_ok"]
    assert "Nope();" not in (new / "Pages/Contact.cshtml.cs").read_text(encoding="utf-8")


def test_mask():
    code = 'var cs = "Data Source=db1;Initial Catalog=Shop;User ID=sa;Password=hunter2";\nvar apiKey = "abc123";\nstring password = GetIt();'
    m = ai_mod.mask(code)
    assert "hunter2" not in m and "db1" not in m and "abc123" not in m and "connection string masked" in m


def test_codebehind_build_and_run(tmp_path):
    dotnet = shutil.which("dotnet")
    if not dotnet:
        pytest.skip("dotnet SDK not installed")
    if not re.search(r"^10\.", subprocess.run([dotnet, "--list-sdks"], capture_output=True, text=True).stdout, re.M):
        pytest.skip(".NET 10 SDK not installed")
    base = tmp_path / "wt"
    shutil.copytree(FIXTURE, base)
    state: dict = {}
    res = runner.apply_steps("t-cb2", base, "", PROJECTS, ["scaffold", "razor_pages", "codebehind"], [], None, state)
    cb = state["codebehind"]
    if not cb["projects"][0]["build_ok"] and any(e["code"].startswith("NU1") for e in cb["projects"][0]["errors"]):
        pytest.skip("NuGet restore failed (offline?)")
    assert cb["projects"][0]["build_ok"] and cb["translated"] == 11 and cb["stubbed"] == 0, res[-1]["notes"]
    out = subprocess.run([dotnet, "build", str(base / "src.net10/Shop.WebForms/Shop.WebForms.csproj"), "-nologo"], capture_output=True, text=True, timeout=600)
    assert out.returncode == 0 and " warning " not in out.stdout.replace("0 Warning(s)", ""), out.stdout[-3000:]
    from tests.webapp import form_fields, serve
    with serve(base / "src.net10/Shop.WebForms/Shop.WebForms.csproj") as c:
        r = c.get("/Contact.aspx")
        f = form_fields(r.text)
        assert r.status_code == 200 and "__DEVATLASSTATE" in f and "__RequestVerificationToken" in f
        r = c.post("/Contact.aspx?handler=Send", data={**f, "TxtName": "Ann", "TxtEmail": "a@b.c", "TxtAge": "30", "DdlTopic": "order", "TxtMessage": "hi"})
        assert r.status_code == 200 and "Thanks, Ann. We will reply soon." in r.text
        r = c.post("/Contact.aspx?handler=Send", data={**f, "TxtName": "", "TxtEmail": "bad"})
        assert r.status_code == 200 and "Thanks" not in r.text and "Name is required" in r.text      # validators stop the post back
        r = c.post("/Contact.aspx?handler=Clear", data=f)
        assert r.status_code == 302 and r.headers["location"] == "/Contact.aspx"
        assert c.post("/Contact.aspx?handler=Send", data={"TxtName": "x"}).status_code == 400      # no anti-forgery token
        p = c.get("/Products.aspx")
        assert p.status_code == 200 and "Tea" in p.text and "Coffee" in p.text and "2 products" in p.text and "Spring" in p.text
        pf = form_fields(p.text)
        # a post back skips the !IsPostBack binding: the offers and categories come back from ViewState
        p2 = c.post("/Products.aspx?handler=CategorySelectedIndexChanged", data={**pf, "DdlCategory": "1"})
        assert p2.status_code == 200 and "Spring" in p2.text and "Drinks" in p2.text and "Tea" in p2.text
        tampered = {**pf, "__DEVATLASSTATE": pf["__DEVATLASSTATE"][:-6] + "AAAAAA"}
        assert c.post("/Products.aspx?handler=CategorySelectedIndexChanged", data=tampered).status_code == 400
        assert c.post("/Products.aspx?handler=AddToCart", data={**pf, "id": "1"}).status_code == 200
        assert "Cart (1)" in c.get("/").text                                                     # Session round trip
